from __future__ import annotations

import csv
import io
import json
import logging
import socket
import time
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote

import httplib2
import requests
from django.conf import settings
from django.core.cache import cache
from google.oauth2 import service_account
from google_auth_httplib2 import AuthorizedHttp
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

logger = logging.getLogger(__name__)

SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"


class SheetError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = 502,
        retry_after: int | None = None,
        google_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
        # Original Google HTTP status, when available. This lets the
        # management API distinguish an access failure (403/404 -> 400 at
        # creation) from a transport failure (502/504) without exposing the
        # raw Google response.
        self.google_status = google_status


class SheetsManager:
    @staticmethod
    def _load_service_account_credentials() -> tuple[dict[str, Any] | None, str | None]:
        raw_json = getattr(settings, "FILEFORGE_PROVIDER_ENV_CREDENTIALS", {}).get(
            "google_drive", {}
        ).get("service_account_json")
        json_file = getattr(settings, "FILEFORGE_PROVIDER_ENV_CREDENTIALS", {}).get(
            "google_drive", {}
        ).get("service_account_file")

        if raw_json:
            try:
                info = raw_json if isinstance(raw_json, dict) else json.loads(raw_json)
                return info, info.get("client_email")
            except (json.JSONDecodeError, TypeError):
                raise SheetError("Google service account configuration is invalid.", status_code=502)
        if json_file:
            try:
                info = json.loads(Path(json_file).read_text(encoding="utf-8"))
                return info, info.get("client_email")
            except (OSError, json.JSONDecodeError):
                raise SheetError("Google service account configuration is invalid.", status_code=502)
        return None, None

    @classmethod
    def get_service_account_email(cls) -> str:
        _, email = cls._load_service_account_credentials()
        if not email:
            raise SheetError(
                "No Google service account is configured.",
                status_code=400,
            )
        return email

    @staticmethod
    def _credentials(info: dict[str, Any]):
        return service_account.Credentials.from_service_account_info(
            info,
            scopes=[SHEETS_SCOPE],
        )

    @classmethod
    def _sheets_service(cls):
        info, _ = cls._load_service_account_credentials()
        if not info:
            raise SheetError(
                "No Google service account is configured.",
                status_code=400,
            )
        # AuthorizedHttp wraps credentials while applying a socket timeout to
        # every Google API call (NFR-2). ``build`` does not expose a timeout
        # argument, so the timeout has to live on the HTTP transport.
        authorized_http = AuthorizedHttp(
            cls._credentials(info),
            http=httplib2.Http(timeout=cls._timeout()),
        )
        return build(
            "sheets",
            "v4",
            http=authorized_http,
            cache_discovery=False,
        )

    @staticmethod
    def _timeout() -> int:
        return int(getattr(settings, "SHEETS_HTTP_TIMEOUT", 10))

    @staticmethod
    def _quote_sheet_name(tab_name: str) -> str:
        """Return an A1-notation-safe quoted sheet name."""
        return "'" + tab_name.replace("'", "''") + "'"

    @classmethod
    def _raise_transport_error(cls, exc: Exception, operation: str) -> None:
        """Map low-level transport failures to safe SheetError responses."""
        if isinstance(exc, (TimeoutError, socket.timeout)):
            raise SheetError("Google Sheets timed out.", status_code=504) from exc
        logger.warning("sheets operation=%s status=network", operation)
        raise SheetError("Could not reach Google Sheets.", status_code=502) from exc

    @staticmethod
    def validate_headers(values: list[list[Any]]) -> tuple[list[str], list[list[str]]]:
        if not values:
            return [], []
        headers = [str(value) for value in values[0]]
        if len(headers) > 50:
            raise SheetError("The sheet has more than 50 columns.", status_code=413)
        # The first row is the header row, so allow 10,000 data rows.
        if len(values) > 10001:
            raise SheetError("The sheet has more than 10,000 rows.", status_code=413)

        blank_headers = [index + 1 for index, header in enumerate(headers) if not header.strip()]
        duplicate_headers = sorted(
            {header for header in headers if headers.count(header) > 1}
        )
        if blank_headers:
            raise SheetError(
                f"Blank header names are not allowed (columns {blank_headers}).",
                status_code=400,
            )
        if duplicate_headers:
            raise SheetError(
                "Duplicate header names are not allowed: "
                + ", ".join(duplicate_headers),
                status_code=400,
            )

        rows: list[list[str]] = []
        for raw_row in values:
            row = ["" if value is None else str(value) for value in raw_row]
            row = (row + [""] * len(headers))[:len(headers)]
            rows.append(row)
        return headers, rows

    @classmethod
    def read_public_csv(cls, spreadsheet_id: str, tab_name: str) -> tuple[list[str], list[dict[str, Any]]]:
        url = (
            f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/gviz/tq"
            f"?tqx=out:csv&sheet={quote(tab_name, safe='')}"
        )
        try:
            response = requests.get(url, timeout=cls._timeout())
        except requests.Timeout as exc:
            raise SheetError("Google Sheets timed out.", status_code=504) from exc
        except requests.RequestException as exc:
            logger.warning(
                "sheets operation=read status=network spreadsheet_id=%s",
                spreadsheet_id,
            )
            raise SheetError("Could not reach Google Sheets.", status_code=502) from exc

        if response.status_code in (403, 404):
            raise SheetError(
                "Google Sheets returned access or not-found information.",
                status_code=502,
                google_status=response.status_code,
            )
        if response.status_code == 429:
            try:
                retry_after = int(response.headers.get("Retry-After", "60"))
            except (TypeError, ValueError):
                retry_after = 60
            raise SheetError(
                "Google Sheets quota is exhausted.",
                status_code=503,
                retry_after=retry_after,
                google_status=429,
            )
        if not response.ok:
            raise SheetError("Could not read the Google Sheet.", status_code=502)

        try:
            values = list(csv.reader(io.StringIO(response.text)))
        except csv.Error as exc:
            raise SheetError("Could not parse the Google Sheet.", status_code=502) from exc
        headers, padded = cls.validate_headers(values)
        return headers, cls._rows_as_objects(headers, padded)

    @classmethod
    def read_private(cls, spreadsheet_id: str, tab_name: str) -> tuple[list[str], list[dict[str, Any]]]:
        try:
            service = cls._sheets_service()
            result = (
                service.spreadsheets()
                .values()
                .get(
                    spreadsheetId=spreadsheet_id,
                    range=cls._quote_sheet_name(tab_name),
                )
                .execute(num_retries=2)
            )
        except HttpError as exc:
            status = exc.resp.status
            if status == 429:
                raise SheetError(
                    "Google Sheets quota is exhausted.",
                    status_code=503,
                    retry_after=60,
                    google_status=429,
                ) from exc
            if status in (403, 404):
                raise SheetError(
                    "Google Sheets returned access or not-found information.",
                    status_code=502,
                    google_status=status,
                ) from exc
            logger.warning(
                "sheets operation=read status=%s",
                status,
            )
            raise SheetError(
                "Could not read the Google Sheet.",
                status_code=502,
                google_status=status,
            ) from exc
        except (httplib2.HttpLib2Error, OSError) as exc:
            cls._raise_transport_error(exc, "read")

        values = result.get("values", [])
        headers, padded = cls.validate_headers(values)
        return headers, cls._rows_as_objects(headers, padded)

    @classmethod
    def validate_access(cls, spreadsheet_id: str, tab_name: str, is_public_sheet: bool) -> tuple[list[str], list[dict[str, Any]]]:
        if is_public_sheet:
            return cls.read_public_csv(spreadsheet_id, tab_name)
        return cls.read_private(spreadsheet_id, tab_name)

    @staticmethod
    def _rows_as_objects(
        headers: list[str],
        padded_rows: list[list[str]],
    ) -> list[dict[str, Any]]:
        if not padded_rows:
            return []
        return [
            {"_id": index, **dict(zip(headers, row))}
            for index, row in enumerate(padded_rows[1:], start=2)
        ]

    @staticmethod
    def cache_key(endpoint_id: int) -> str:
        return f"sheets:{endpoint_id}:rows"

    @classmethod
    def read_endpoint(
        cls,
        endpoint,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        key = cls.cache_key(endpoint.pk)
        cached = cache.get(key)
        if cached is not None:
            return cached["headers"], cached["rows"]

        lock_key = f"{key}:lock"
        if cache.add(lock_key, 1, timeout=10):
            try:
                if endpoint.is_public_sheet:
                    headers, rows = cls.read_public_csv(
                        endpoint.spreadsheet_id,
                        endpoint.tab_name,
                    )
                else:
                    headers, rows = cls.read_private(
                        endpoint.spreadsheet_id,
                        endpoint.tab_name,
                    )
                cache.set(
                    key,
                    {"headers": headers, "rows": rows},
                    timeout=int(getattr(settings, "SHEETS_CACHE_TTL", 30)),
                )
                return headers, rows
            finally:
                cache.delete(lock_key)

        time.sleep(0.1)
        cached = cache.get(key)
        if cached is not None:
            return cached["headers"], cached["rows"]
        if endpoint.is_public_sheet:
            return cls.read_public_csv(endpoint.spreadsheet_id, endpoint.tab_name)
        return cls.read_private(endpoint.spreadsheet_id, endpoint.tab_name)

    @classmethod
    def invalidate_endpoint(cls, endpoint) -> None:
        cache.delete(cls.cache_key(endpoint.pk))
        cache.delete(f"{cls.cache_key(endpoint.pk)}:lock")

    @classmethod
    def _sheet_name_range(cls, tab_name: str, row_id: int) -> str:
        return f"{cls._quote_sheet_name(tab_name)}!A{row_id}"

    @classmethod
    def acquire_write_lock(cls, spreadsheet_id: str) -> bool:
        return cache.add(
            f"sheets:write-lock:{spreadsheet_id}",
            1,
            timeout=30,
        )

    @classmethod
    def release_write_lock(cls, spreadsheet_id: str) -> None:
        cache.delete(f"sheets:write-lock:{spreadsheet_id}")

    @classmethod
    def append_row(
        cls,
        endpoint,
        headers: list[str],
        values: list[Any],
    ) -> dict[str, Any]:
        clean_values = ["" if value is None else str(value) for value in values]
        try:
            service = cls._sheets_service()
            result = (
                service.spreadsheets()
                .values()
                .append(
                    spreadsheetId=endpoint.spreadsheet_id,
                    range=cls._quote_sheet_name(endpoint.tab_name),
                    valueInputOption="RAW",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [clean_values]},
                )
                .execute(num_retries=2)
            )
            updated_range = result.get("updates", {}).get("updatedRange", "")
            row_id = cls._extract_row_id(updated_range)
        except HttpError as exc:
            cls._raise_write_http_error(exc)
        except (httplib2.HttpLib2Error, OSError) as exc:
            cls._raise_transport_error(exc, "write")
        cls.invalidate_endpoint(endpoint)
        # Build the response from the values we just wrote instead of
        # re-reading. A public CSV re-read can be served from Google's cache
        # and miss the new row, producing a stale body or a spurious 404.
        return {"_id": row_id, **dict(zip(headers, clean_values))}

    @classmethod
    def update_row(
        cls,
        endpoint,
        row_id: int,
        updates: Mapping[str, Any],
    ) -> dict[str, Any]:
        headers, rows = cls.read_private(endpoint.spreadsheet_id, endpoint.tab_name)
        target = next((row for row in rows if row["_id"] == row_id), None)
        if target is None:
            raise SheetError("Row not found.", status_code=404)

        current_values = [target.get(header, "") for header in headers]
        for index, header in enumerate(headers):
            if header in updates:
                value = updates[header]
                current_values[index] = "" if value is None else str(value)

        try:
            service = cls._sheets_service()
            (
                service.spreadsheets()
                .values()
                .update(
                    spreadsheetId=endpoint.spreadsheet_id,
                    range=cls._sheet_name_range(endpoint.tab_name, row_id),
                    valueInputOption="RAW",
                    body={"values": [current_values]},
                )
                .execute(num_retries=2)
            )
        except HttpError as exc:
            cls._raise_write_http_error(exc)
        except (httplib2.HttpLib2Error, OSError) as exc:
            cls._raise_transport_error(exc, "write")
        cls.invalidate_endpoint(endpoint)
        return {"_id": row_id, **dict(zip(headers, current_values))}

    @classmethod
    def delete_row(cls, endpoint, row_id: int) -> None:
        _headers, rows = cls.read_private(endpoint.spreadsheet_id, endpoint.tab_name)
        if not any(row["_id"] == row_id for row in rows):
            raise SheetError("Row not found.", status_code=404)

        try:
            service = cls._sheets_service()
            metadata = (
                service.spreadsheets()
                .get(
                    spreadsheetId=endpoint.spreadsheet_id,
                    fields="sheets(properties(sheetId,title))",
                )
                .execute(num_retries=2)
            )
            sheet_id = next(
                (
                    sheet["properties"]["sheetId"]
                    for sheet in metadata.get("sheets", [])
                    if sheet["properties"]["title"] == endpoint.tab_name
                ),
                None,
            )
            if sheet_id is None:
                raise SheetError("The configured sheet tab was not found.", status_code=502)
            (
                service.spreadsheets()
                .batchUpdate(
                    spreadsheetId=endpoint.spreadsheet_id,
                    body={
                        "requests": [
                            {
                                "deleteDimension": {
                                    "range": {
                                        "sheetId": sheet_id,
                                        "dimension": "ROWS",
                                        "startIndex": row_id - 1,
                                        "endIndex": row_id,
                                    }
                                }
                            }
                        ]
                    },
                )
                .execute(num_retries=2)
            )
        except HttpError as exc:
            cls._raise_write_http_error(exc)
        except (httplib2.HttpLib2Error, OSError) as exc:
            cls._raise_transport_error(exc, "write")
        cls.invalidate_endpoint(endpoint)

    @classmethod
    def get_row(cls, endpoint, row_id: int) -> dict[str, Any]:
        headers, rows = cls.read_endpoint(endpoint)
        row = next((row for row in rows if row["_id"] == row_id), None)
        if row is None:
            raise SheetError("Row not found.", status_code=404)
        return row

    @staticmethod
    def _extract_row_id(updated_range: str) -> int:
        import re
        match = re.search(r"!A([0-9]+)(?::|$)", updated_range)
        if match:
            return int(match.group(1))
        return 2

    @classmethod
    def _raise_write_http_error(cls, exc: HttpError) -> None:
        status = exc.resp.status
        if status == 429:
            raise SheetError(
                "Google Sheets quota is exhausted.",
                status_code=503,
                retry_after=60,
                google_status=429,
            ) from exc
        if status in (403, 404):
            raise SheetError(
                "Could not update the sheet. The service account needs Editor access "
                "and the spreadsheet and tab must exist.",
                status_code=502,
                google_status=status,
            ) from exc
        logger.warning(
            "sheets operation=write status=%s",
            status,
        )
        raise SheetError(
            "Could not update the Google Sheet.",
            status_code=502,
            google_status=status,
        ) from exc

"""Google Drive provider implementation.

Authentication modes (in priority order):
  1. OAuth2 refresh token — credentials keys:
       ``oauth2_client_id``, ``oauth2_client_secret``, ``oauth2_refresh_token``
     Suitable for personal Google Drive accounts (adapted from MuseWave-Backend).

  2. Service account — credentials keys:
       ``service_account_json``  (JSON string or dict)
       OR ``service_account_file`` (filesystem path to the JSON key file)
     Suitable for Google Workspace / shared drives.

Optional credential keys (both modes):
  ``folder_id`` — parent Drive folder ID to upload files into.
"""
from __future__ import annotations

import io
import json
import logging
from pathlib import Path
from typing import Any, BinaryIO, Generator, Mapping

from .base import (
    BaseStorageProvider,
    DirectUploadTicket,
    ProviderConfigurationError,
    ProviderError,
    UploadResult,
)

logger = logging.getLogger(__name__)

_SCOPES = ["https://www.googleapis.com/auth/drive"]
_CHUNK_SIZE = 5 * 1024 * 1024  # 5 MB — matches MuseWave default
_DRIVE_API = "https://www.googleapis.com/drive/v3"
_DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"


class GoogleDriveProvider(BaseStorageProvider):
    """Upload, download, stream, and manage files in Google Drive.

    Supports both OAuth2 refresh-token credentials (personal Drive) and
    service-account credentials (Workspace / shared drives).
    """

    name = "google_drive"
    supports_direct_upload = True
    supports_streaming = True
    supports_folders = True

    def __init__(self, credentials: Mapping[str, Any] | None = None) -> None:
        super().__init__(credentials)
        self._session = None  # lazy-initialised requests session

    _OAUTH2_KEYS = (
        "oauth2_client_id",
        "oauth2_client_secret",
        "oauth2_refresh_token",
    )

    def validate_credentials(self) -> None:
        """Require a complete OAuth2 set or a valid service account.

        Partial OAuth2 credentials are rejected: a caller must provide all
        three OAuth2 keys, or a service account, but never rely on a mix of
        supplied and missing keys.
        """
        oauth_present = [k for k in self._OAUTH2_KEYS if self.credentials.get(k)]
        if len(oauth_present) == len(self._OAUTH2_KEYS):
            return

        sa_json = self.credentials.get("service_account_json")
        if sa_json:
            self._validate_service_account_json(sa_json)
            return

        sa_file = self.credentials.get("service_account_file")
        if sa_file:
            self._validate_service_account_file(sa_file)
            return

        if oauth_present:
            missing = [k for k in self._OAUTH2_KEYS if k not in oauth_present]
            raise ProviderConfigurationError(
                "Google Drive OAuth2 credentials for this app are incomplete; "
                f"missing: {', '.join(missing)}. Provide all three OAuth2 keys "
                "(oauth2_client_id, oauth2_client_secret, oauth2_refresh_token), "
                "or a service account (service_account_json / service_account_file)."
            )

        raise ProviderConfigurationError(
            "No usable Google Drive credentials are configured for this app. "
            "Provide OAuth2 credentials (oauth2_client_id, oauth2_client_secret, "
            "oauth2_refresh_token) or a service account "
            "(service_account_json / service_account_file)."
        )

    @staticmethod
    def _validate_service_account_json(raw: Any) -> None:
        if isinstance(raw, dict):
            info = raw
        else:
            try:
                info = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise ProviderConfigurationError(
                    "Google Drive service_account_json for this app is not valid JSON."
                ) from exc
        if not isinstance(info, dict):
            raise ProviderConfigurationError(
                "Google Drive service_account_json for this app must be a JSON object."
            )

    @staticmethod
    def _validate_service_account_file(path: Any) -> None:
        try:
            info = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, TypeError, ValueError) as exc:
            raise ProviderConfigurationError(
                "Google Drive service_account_file for this app could not be read "
                "as a JSON key file."
            ) from exc
        if not isinstance(info, dict):
            raise ProviderConfigurationError(
                "Google Drive service_account_file for this app must contain a JSON object."
            )

    # ------------------------------------------------------------------
    # Auth helpers
    # ------------------------------------------------------------------

    def _authorized_session(self):
        """Return a cached ``requests``-based Drive session.

        Google's ``httplib2`` transport cannot reach the internet through the
        PythonAnywhere outbound proxy on free accounts.  ``google-auth``'s
        ``AuthorizedSession`` uses ``requests``, which does honour the proxy.
        """
        if self._session is not None:
            return self._session

        try:
            from google.auth.transport.requests import AuthorizedSession
        except ImportError as exc:
            raise ProviderConfigurationError(
                "google-auth with requests support is not installed"
            ) from exc

        creds = self._build_oauth2_credentials() or self._build_service_account_credentials()
        if creds is None:
            raise ProviderConfigurationError(
                "Google Drive provider requires OAuth2 credentials "
                "(oauth2_client_id / oauth2_client_secret / oauth2_refresh_token) "
                "or service-account credentials "
                "(service_account_json or service_account_file)."
            )

        self._session = AuthorizedSession(creds)
        return self._session

    def _drive_request(
        self,
        method: str,
        path: str,
        *,
        label: str,
        timeout: int = 30,
        **kwargs: Any,
    ):
        """Issue a Drive REST request through the requests-based session."""
        try:
            response = self._authorized_session().request(
                method,
                f"{_DRIVE_API}{path}",
                timeout=timeout,
                **kwargs,
            )
            response.raise_for_status()
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"Google Drive {label} failed: {exc}") from exc
        return response

    @staticmethod
    def _prepare_file(file: BinaryIO, size: int | None) -> tuple[BinaryIO, int]:
        """Return a file positioned at 0 plus its total byte size."""
        if size is None and hasattr(file, "seek") and hasattr(file, "tell"):
            try:
                file.seek(0, 2)
                size = file.tell()
                file.seek(0)
            except (OSError, ValueError):
                size = None

        if size is None:
            data = file.read()
            file = io.BytesIO(data)
            size = len(data)

        try:
            file.seek(0)
        except (AttributeError, OSError, ValueError):
            pass
        return file, int(size)

    def _start_resumable_session(
        self,
        *,
        metadata: Mapping[str, Any],
        content_type: str,
        size: int | None,
        file_id: str | None = None,
    ) -> str:
        """Create a Drive resumable-upload session and return its URL."""
        method = "PATCH" if file_id else "POST"
        path = f"/{file_id}" if file_id else ""
        headers = {"X-Upload-Content-Type": content_type}
        if size is not None:
            headers["X-Upload-Content-Length"] = str(size)
        try:
            response = self._authorized_session().request(
                method,
                f"{_DRIVE_UPLOAD_API}{path}",
                params={
                    "uploadType": "resumable",
                    "supportsAllDrives": "true",
                    "fields": (
                        "id, name, size, mimeType, webViewLink, webContentLink"
                    ),
                },
                json=metadata,
                headers=headers,
                timeout=60,
            )
            response.raise_for_status()
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                f"Google Drive upload session failed: {exc}"
            ) from exc

        session_url = response.headers.get("Location")
        if not session_url:
            raise ProviderError(
                "Drive did not return a resumable upload Location header."
            )
        return session_url

    def _upload_file_to_session(
        self,
        session_url: str,
        file: BinaryIO,
        *,
        content_type: str,
        size: int,
    ) -> dict[str, Any]:
        """PUT *file* to a resumable session in ``_CHUNK_SIZE`` chunks."""
        session = self._authorized_session()

        if size == 0:
            try:
                response = session.put(
                    session_url,
                    data=b"",
                    headers={
                        "Content-Type": content_type,
                        "Content-Range": "bytes */0",
                    },
                    timeout=60,
                )
                response.raise_for_status()
            except Exception as exc:
                raise ProviderError(f"Google Drive upload failed: {exc}") from exc
            return self._json_or_empty(response)

        offset = 0
        while offset < size:
            chunk = file.read(min(_CHUNK_SIZE, size - offset))
            if not chunk:
                raise ProviderError(
                    "Google Drive upload ended before all bytes were sent."
                )

            start = offset
            end = offset + len(chunk) - 1
            try:
                response = session.put(
                    session_url,
                    data=chunk,
                    headers={
                        "Content-Type": content_type,
                        "Content-Range": f"bytes {start}-{end}/{size}",
                    },
                    timeout=600,
                )
            except Exception as exc:
                raise ProviderError(
                    f"Google Drive upload chunk failed: {exc}"
                ) from exc

            if response.status_code == 308:
                offset = end + 1
                continue

            try:
                response.raise_for_status()
            except Exception as exc:
                raise ProviderError(
                    f"Google Drive upload failed: {exc}"
                ) from exc
            return self._json_or_empty(response)

        raise ProviderError(
            "Google Drive upload finished without a final response."
        )

    @staticmethod
    def _json_or_empty(response: Any) -> dict[str, Any]:
        if not getattr(response, "content", b""):
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    def _build_oauth2_credentials(self):
        """Build OAuth2 refresh-token credentials (adapted from MuseWave-Backend).

        Proactively refreshes the access token so credential errors surface early.
        """
        client_id = self.credentials.get("oauth2_client_id")
        client_secret = self.credentials.get("oauth2_client_secret")
        refresh_token = self.credentials.get("oauth2_refresh_token")

        if not all([client_id, client_secret, refresh_token]):
            return None

        try:
            from google.oauth2.credentials import Credentials
            from google.auth.transport.requests import Request
        except ImportError as exc:
            raise ProviderConfigurationError(
                "google-auth is not installed"
            ) from exc

        creds = Credentials(
            token=None,
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=_SCOPES,
        )
        if not creds.valid:
            creds.refresh(Request())

        logger.info("Google Drive: authenticated via OAuth2 refresh token")
        return creds

    def _build_service_account_credentials(self):
        """Build service-account credentials from a JSON blob or file path."""
        sa_json = self.credentials.get("service_account_json")
        sa_file = self.credentials.get("service_account_file")

        if not sa_json and not sa_file:
            return None

        try:
            from google.oauth2 import service_account
        except ImportError as exc:
            raise ProviderConfigurationError(
                "google-auth is not installed"
            ) from exc

        if sa_json:
            info = sa_json if isinstance(sa_json, dict) else json.loads(sa_json)
            creds = service_account.Credentials.from_service_account_info(
                info, scopes=_SCOPES
            )
        else:
            creds = service_account.Credentials.from_service_account_file(
                sa_file, scopes=_SCOPES
            )

        logger.info("Google Drive: authenticated via service account")
        return creds

    def _folder_id(self) -> str | None:
        return self.credentials.get("folder_id") or None

    # ------------------------------------------------------------------
    # Folder utilities (adapted from MuseWave-Backend folder_manager)
    # ------------------------------------------------------------------

    @staticmethod
    def _escape_query_value(value: str) -> str:
        """Escape a value for use inside a Drive API ``q`` query string."""
        return value.replace("\\", "\\\\").replace("'", "\\'")

    def _find_folder(self, name: str, parent_id: str) -> dict[str, Any] | None:
        """Return metadata for the folder *name* inside *parent_id*, if any."""
        safe_name = self._escape_query_value(name)
        query = (
            f"mimeType='application/vnd.google-apps.folder' "
            f"and name='{safe_name}' "
            f"and '{parent_id}' in parents "
            f"and trashed=false"
        )
        results = self._drive_request(
            "GET",
            "/files",
            label="folder search",
            params={
                "q": query,
                "fields": "files(id, name, createdTime, modifiedTime)",
                "spaces": "drive",
                "pageSize": 1000,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        ).json()

        files = results.get("files", [])
        return files[0] if files else None

    def find_or_create_folder(self, name: str, parent_id: str) -> str:
        """Return the Drive folder ID for *name* inside *parent_id*.

        Creates the folder if it does not already exist.  Adapted from
        MuseWave-Backend's ``folder_manager._find_or_create_folder``.
        """
        existing = self._find_folder(name, parent_id)
        if existing is not None:
            return existing["id"]

        metadata = {
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        }
        folder = self._drive_request(
            "POST",
            "/files",
            label="folder creation",
            params={"supportsAllDrives": "true", "fields": "id"},
            json=metadata,
        ).json()

        logger.info(
            "Google Drive: created folder '%s' (id=%s) under parent=%s",
            name, folder["id"], parent_id,
        )
        return folder["id"]

    def _get_folder_metadata(self, folder_id: str) -> dict[str, Any]:
        return self._drive_request(
            "GET",
            f"/files/{folder_id}",
            label="folder metadata fetch",
            params={
                "fields": "id, name, createdTime, modifiedTime",
                "supportsAllDrives": "true",
            },
        ).json()

    def _resolve_folder_path(
        self, path: str, *, create: bool = False
    ) -> tuple[str, str]:
        """Resolve a folder path relative to the configured root folder.

        Returns ``(folder_id, normalized_path)``.  When *create* is true,
        missing intermediate folders are created.  When false, a missing
        folder raises :class:`ProviderError`.
        """
        normalized = (path or "").strip("/")
        if not normalized:
            return self._folder_id() or "root", ""

        parent_id = self._folder_id() or "root"
        for part in normalized.split("/"):
            if not part:
                continue
            if create:
                parent_id = self.find_or_create_folder(part, parent_id)
            else:
                folder = self._find_folder(part, parent_id)
                if folder is None:
                    raise ProviderError(
                        f"Google Drive folder not found: {normalized}"
                    )
                parent_id = folder["id"]
        return parent_id, normalized

    # ------------------------------------------------------------------
    # Folder operations
    # ------------------------------------------------------------------

    def list_folders(self, path: str = "", **kwargs: Any) -> list[dict[str, Any]]:
        """List child folders under *path* relative to the configured root."""
        parent_id, normalized = self._resolve_folder_path(path)
        query = (
            "mimeType='application/vnd.google-apps.folder' "
            f"and '{parent_id}' in parents "
            "and trashed=false"
        )
        results = self._drive_request(
            "GET",
            "/files",
            label="folder listing",
            params={
                "q": query,
                "fields": "files(id, name, createdTime, modifiedTime)",
                "spaces": "drive",
                "orderBy": "name",
                "pageSize": 1000,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            },
        ).json()

        folders = []
        for item in results.get("files", []):
            name = item.get("name", "")
            folders.append(
                {
                    "name": name,
                    "path": f"{normalized}/{name}" if normalized else name,
                    "created_at": item.get("createdTime"),
                    "updated_at": item.get("modifiedTime"),
                }
            )
        return folders

    def create_folder(self, path: str, **kwargs: Any) -> dict[str, Any]:
        """Create *path* (including missing parents) under the configured root."""
        normalized = (path or "").strip("/")
        if not normalized:
            raise ProviderError("Google Drive folder path must not be empty.")

        folder_id, normalized = self._resolve_folder_path(normalized, create=True)
        metadata = self._get_folder_metadata(folder_id)
        return {
            "name": metadata.get("name", normalized.split("/")[-1]),
            "path": normalized,
            "created_at": metadata.get("createdTime"),
            "updated_at": metadata.get("modifiedTime"),
        }

    def delete_folder(self, path: str, **kwargs: Any) -> None:
        """Permanently delete the folder at *path* and its contents."""
        normalized = (path or "").strip("/")
        if not normalized:
            raise ProviderError("Google Drive folder path must not be empty.")

        folder_id, _ = self._resolve_folder_path(normalized)
        self._drive_request(
            "DELETE",
            f"/files/{folder_id}",
            label="folder deletion",
            params={"supportsAllDrives": "true"},
        )
        logger.info(
            "Google Drive: deleted folder '%s' (id=%s)", normalized, folder_id
        )

    # ------------------------------------------------------------------
    # Core CRUD
    # ------------------------------------------------------------------

    def _build_upload_metadata(
        self, path: str, folder: str | None
    ) -> dict[str, Any]:
        """Build Drive file metadata, resolving the destination folder."""
        body: dict[str, Any] = {"name": path}

        if folder:
            # A folder value with no slash is treated as a Drive folder ID;
            # otherwise it is a path relative to the configured root.
            if "/" not in folder:
                body["parents"] = [folder]
            else:
                parent_id = self._folder_id() or "root"
                for part in folder.split("/"):
                    if part:
                        parent_id = self.find_or_create_folder(part, parent_id)
                body["parents"] = [parent_id]
        else:
            folder_id = self._folder_id()
            if folder_id:
                body["parents"] = [folder_id]

        return body

    def upload(
        self,
        file: BinaryIO,
        path: str,
        *,
        content_type: str | None = None,
        size: int | None = None,
        folder: str | None = None,
        **kwargs: Any,
    ) -> UploadResult:
        """Upload *file* using a resumable chunked session (5 MB chunks)."""
        file, size = self._prepare_file(file, size)
        content_type = content_type or "application/octet-stream"
        body = self._build_upload_metadata(path, folder)

        session_url = self._start_resumable_session(
            metadata=body,
            content_type=content_type,
            size=size,
        )
        response = self._upload_file_to_session(
            session_url,
            file,
            content_type=content_type,
            size=size,
        )

        file_id = response.get("id")
        if not file_id:
            raise ProviderError(
                "Google Drive upload completed without returning a file id."
            )

        logger.info(
            "Google Drive: uploaded '%s' (file_id=%s, folder=%s)",
            path, file_id, folder,
        )
        return UploadResult(
            provider_file_id=file_id,
            url=response.get("webViewLink") or response.get("webContentLink"),
            metadata={
                "mime_type": response.get("mimeType"),
                "size": response.get("size") or size,
                "name": response.get("name") or path,
            },
        )

    def download(self, file_id: str, **kwargs: Any) -> bytes:
        """Download the full content of *file_id* into memory."""
        buf = io.BytesIO()
        for chunk in self.stream(file_id):
            buf.write(chunk)
        return buf.getvalue()

    def stream(
        self,
        file_id: str,
        *,
        start: int = 0,
        end: int | None = None,
        **kwargs: Any,
    ) -> Generator[bytes, None, None]:
        """Yield byte chunks for *file_id*, honouring Range byte offsets."""
        meta = self._drive_request(
            "GET",
            f"/files/{file_id}",
            label="metadata fetch",
            params={
                "fields": "size, mimeType",
                "supportsAllDrives": "true",
            },
        ).json()

        total_size = int(meta.get("size") or 0)
        if total_size == 0:
            return
        if end is None or end >= total_size:
            end = total_size - 1
        if start < 0:
            start = 0
        if start > end:
            return

        response = self._drive_request(
            "GET",
            f"/files/{file_id}",
            label="stream",
            params={"alt": "media", "supportsAllDrives": "true"},
            headers={"Range": f"bytes={start}-{end}"},
            stream=True,
            timeout=120,
        )

        offset = start if response.status_code == 206 else 0
        try:
            for chunk in response.iter_content(chunk_size=_CHUNK_SIZE):
                if not chunk:
                    continue

                chunk_start = offset
                chunk_end = offset + len(chunk) - 1
                offset += len(chunk)

                if chunk_end < start:
                    continue
                if chunk_start > end:
                    return

                slice_start = max(0, start - chunk_start)
                slice_end = min(len(chunk), end - chunk_start + 1)
                yield chunk[slice_start:slice_end]
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(f"Google Drive stream failed: {exc}") from exc
        finally:
            response.close()

    def delete(self, file_id: str, **kwargs: Any) -> None:
        self._drive_request(
            "DELETE",
            f"/files/{file_id}",
            label="delete",
            params={"supportsAllDrives": "true"},
        )
        logger.info("Google Drive: deleted file_id=%s", file_id)

    def update(self, file_id: str, **kwargs: Any) -> dict[str, Any]:
        fields = "id, name, mimeType, webViewLink, webContentLink"
        body: dict[str, Any] = {}
        if "name" in kwargs:
            body["name"] = kwargs["name"]

        file_obj = kwargs.get("file")
        if file_obj is not None:
            file_obj, size = self._prepare_file(file_obj, kwargs.get("size"))
            content_type = kwargs.get("content_type") or "application/octet-stream"
            session_url = self._start_resumable_session(
                metadata=body,
                content_type=content_type,
                size=size,
                file_id=file_id,
            )
            response = self._upload_file_to_session(
                session_url,
                file_obj,
                content_type=content_type,
                size=size,
            )
        else:
            response = self._drive_request(
                "PATCH",
                f"/files/{file_id}",
                label="update",
                params={"supportsAllDrives": "true", "fields": fields},
                json=body,
            ).json()

        logger.info("Google Drive: updated file_id=%s", file_id)
        return response

    def get_url(self, file_id: str, **kwargs: Any) -> str:
        response = self._drive_request(
            "GET",
            f"/files/{file_id}",
            label="get_url",
            params={
                "fields": "id, webViewLink, webContentLink",
                "supportsAllDrives": "true",
            },
        ).json()
        return response.get("webViewLink") or response.get("webContentLink") or ""

    # ------------------------------------------------------------------
    # Direct upload (resumable session URL)
    # ------------------------------------------------------------------

    def generate_upload_url(
        self,
        path: str,
        *,
        content_type: str | None = None,
        size: int | None = None,
        folder: str | None = None,
        **kwargs: Any,
    ) -> DirectUploadTicket:
        """Create a Drive resumable upload session and return its session URL.

        The client PUTs the file bytes directly to ``upload_url``.  After
        completion Drive responds with the new file metadata.
        """
        content_type = content_type or "application/octet-stream"
        body = self._build_upload_metadata(path, folder)
        session_url = self._start_resumable_session(
            metadata=body,
            content_type=content_type,
            size=size,
        )

        return DirectUploadTicket(
            upload_url=session_url,
            method="PUT",
            headers={"Content-Type": content_type},
            provider_ref={"path": path},
        )

    def finalize_direct_upload(
        self, data: Mapping[str, Any]
    ) -> UploadResult:
        """Look up file metadata after the client has finished uploading."""
        provider_file_id = data.get("provider_file_id")
        if not provider_file_id:
            raise ProviderError(
                "Google Drive finalize requires `provider_file_id`."
            )
        response = self._drive_request(
            "GET",
            f"/files/{provider_file_id}",
            label="finalize lookup",
            params={
                "fields": (
                    "id, name, size, mimeType, webViewLink, webContentLink"
                ),
                "supportsAllDrives": "true",
            },
        ).json()

        return UploadResult(
            provider_file_id=response["id"],
            url=response.get("webViewLink") or response.get("webContentLink"),
            metadata={
                "mime_type": response.get("mimeType"),
                "size": response.get("size"),
                "name": response.get("name"),
            },
        )

from __future__ import annotations

import re
from typing import Any

from django.db import IntegrityError, transaction
from django.utils.text import slugify
from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.exceptions import MethodNotAllowed
from rest_framework.permissions import AllowAny
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from fileforge.renderers import ReadOnlyBrowsableAPIRenderer
from fileforge_auth.authentication import ApiKeyAuthentication
from fileforge_auth.models import ApiKey, App
from fileforge_auth.permissions import IsAuthenticatedDeveloper
from .models import SheetEndpoint
from .serializers import (
    SheetEndpointCreateSerializer,
    SheetEndpointPatchSerializer,
    SheetEndpointSerializer,
)
from .services.sheets_manager import SheetError, SheetsManager
from .throttles import SheetsAnonThrottle, SheetsKeyThrottle, SheetsWriteThrottle


def _sheet_error_response(exc: SheetError) -> Response:
    response = Response({"detail": str(exc)}, status=exc.status_code)
    if exc.retry_after:
        response["Retry-After"] = str(exc.retry_after)
    return response


def _validation_error_response(exc: SheetError, is_public: bool) -> Response:
    """Build the response for a create/PATCH access-validation failure.

    Google 403/404 become a 400 with an actionable message. Size, quota and
    timeout errors keep their specific status codes (413/503/504) so callers
    can tell them apart. Other transport failures are reported as 400 during
    validation, matching FR-3.
    """
    if exc.status_code in (400, 413, 503, 504):
        return _sheet_error_response(exc)

    if exc.google_status in (403, 404) or exc.status_code in (403, 404):
        if is_public:
            message = (
                "The sheet could not be read. Make sure it is published "
                "or publicly accessible."
            )
        else:
            try:
                email = SheetsManager.get_service_account_email()
                message = (
                    "The sheet could not be read. Share it with "
                    f"{email} as Viewer."
                )
            except SheetError:
                message = (
                    "The sheet could not be read and no Google service "
                    "account is configured."
                )
    else:
        message = f"The sheet could not be read. {exc}"
    return Response({"detail": message}, status=status.HTTP_400_BAD_REQUEST)


class SheetEndpointListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticatedDeveloper]

    def _get_app(self, request, app_id: int) -> App:
        return get_object_or_404(App, pk=app_id, developer=request.user)

    def get(self, request, app_id: int):
        app = self._get_app(request, app_id)
        endpoints = SheetEndpoint.objects.filter(app=app)
        return Response(
            SheetEndpointSerializer(
                endpoints,
                many=True,
                context={"request": request},
            ).data
        )

    def post(self, request, app_id: int):
        app = self._get_app(request, app_id)
        serializer = SheetEndpointCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        match = re.search(
            r"/spreadsheets/d/([A-Za-z0-9_-]+)",
            data["sheet_url"],
        )
        spreadsheet_id = match.group(1)

        try:
            SheetsManager.validate_access(
                spreadsheet_id,
                data["tab_name"],
                data["is_public_sheet"],
            )
        except SheetError as exc:
            return _validation_error_response(exc, data["is_public_sheet"])

        base_slug = (slugify(data["name"]) or "sheet")[:50]
        endpoint = None
        suffix = 1
        while True:
            suffix_text = "" if suffix == 1 else f"-{suffix}"
            # Keep the full slug within the model's 50-character limit even
            # after appending a collision suffix.
            candidate = f"{base_slug[: 50 - len(suffix_text)]}{suffix_text}"
            try:
                with transaction.atomic():
                    endpoint = SheetEndpoint.objects.create(
                        app=app,
                        name=data["name"],
                        slug=candidate,
                        spreadsheet_id=spreadsheet_id,
                        tab_name=data["tab_name"],
                        is_public_sheet=data["is_public_sheet"],
                        allow_get=data["allow_get"],
                        allow_post=data["allow_post"],
                        allow_put=data["allow_put"],
                        allow_delete=data["allow_delete"],
                        read_requires_key=data["read_requires_key"],
                    )
                break
            except IntegrityError:
                suffix += 1
                if suffix > 1000:
                    return Response(
                        {"detail": "Could not generate a unique slug."},
                        status=status.HTTP_409_CONFLICT,
                    )

        return Response(
            SheetEndpointSerializer(endpoint, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )


class SheetEndpointDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticatedDeveloper]

    def _get_endpoint(self, request, app_id: int, pk: int) -> SheetEndpoint:
        app = get_object_or_404(App, pk=app_id, developer=request.user)
        return get_object_or_404(SheetEndpoint, pk=pk, app=app)

    def get(self, request, app_id: int, pk: int):
        endpoint = self._get_endpoint(request, app_id, pk)
        return Response(
            SheetEndpointSerializer(endpoint, context={"request": request}).data
        )

    def patch(self, request, app_id: int, pk: int):
        endpoint = self._get_endpoint(request, app_id, pk)
        old_tab = endpoint.tab_name
        old_public = endpoint.is_public_sheet
        serializer = SheetEndpointPatchSerializer(
            endpoint,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()

        if endpoint.tab_name != old_tab or endpoint.is_public_sheet != old_public:
            attempted_public = endpoint.is_public_sheet
            try:
                SheetsManager.validate_access(
                    endpoint.spreadsheet_id,
                    endpoint.tab_name,
                    endpoint.is_public_sheet,
                )
            except SheetError as exc:
                endpoint.tab_name = old_tab
                endpoint.is_public_sheet = old_public
                endpoint.save(update_fields=["tab_name", "is_public_sheet", "updated_at"])
                return _validation_error_response(exc, attempted_public)
            SheetsManager.invalidate_endpoint(endpoint)

        return Response(
            SheetEndpointSerializer(endpoint, context={"request": request}).data
        )

    def delete(self, request, app_id: int, pk: int):
        endpoint = self._get_endpoint(request, app_id, pk)
        SheetsManager.invalidate_endpoint(endpoint)
        endpoint.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class SheetServiceAccountView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticatedDeveloper]

    def get(self, request, app_id: int):
        get_object_or_404(App, pk=app_id, developer=request.user)
        try:
            email = SheetsManager.get_service_account_email()
        except SheetError as exc:
            return _sheet_error_response(exc)
        return Response({"email": email})


class SheetDataView(APIView):
    authentication_classes = [ApiKeyAuthentication]
    permission_classes = [AllowAny]
    # Browser visits get a read-only browsable page; API clients still get
    # JSON. The page omits forms because writes require an Authorization
    # header a plain HTML form cannot send.
    renderer_classes = [JSONRenderer, ReadOnlyBrowsableAPIRenderer]
    throttle_classes = [
        SheetsAnonThrottle,
        SheetsKeyThrottle,
        SheetsWriteThrottle,
    ]

    def dispatch(self, request, *args, **kwargs):
        slug = kwargs.get("slug")
        self.endpoint = (
            get_object_or_404(SheetEndpoint, slug=slug, is_active=True)
            if slug
            else None
        )
        return super().dispatch(request, *args, **kwargs)

    def _endpoint_by_slug(self, slug: str) -> SheetEndpoint:
        try:
            return SheetEndpoint.objects.get(slug=slug, is_active=True)
        except SheetEndpoint.DoesNotExist:
            from django.http import Http404
            raise Http404

    def _enabled_methods(self, endpoint: SheetEndpoint) -> list[str]:
        return [
            method
            for method, enabled in (
                ("GET", endpoint.allow_get),
                ("POST", endpoint.allow_post),
                ("PUT", endpoint.allow_put),
                ("DELETE", endpoint.allow_delete),
            )
            if enabled
        ]

    def _method_enabled(self, endpoint: SheetEndpoint, method: str) -> bool:
        if method == "OPTIONS":
            return True
        return {
            "GET": endpoint.allow_get,
            "POST": endpoint.allow_post,
            "PUT": endpoint.allow_put,
            "DELETE": endpoint.allow_delete,
        }.get(method, False)

    @property
    def default_response_headers(self):
        # DRF's default ``Allow`` header lists every method the view
        # implements (get/post/put/delete/head/options) and finalize_response
        # copies it over any header set in handle_exception(). The Sheets
        # contract requires the 405 ``Allow`` header to list only the methods
        # enabled on the endpoint, which handle_exception() sets. Drop the
        # default so it does not clobber that value.
        headers = super().default_response_headers
        headers.pop("Allow", None)
        return headers

    def initial(self, request, *args, **kwargs):
        # Enforce the method flag before authentication so the documented
        # order (404 -> 405 -> 401/403 -> 400) holds even when an invalid key
        # is supplied to a disabled method.
        if self.endpoint is not None and not self._method_enabled(
            self.endpoint, request.method
        ):
            raise MethodNotAllowed(
                request.method,
                detail="Method is not enabled for this endpoint.",
            )
        super().initial(request, *args, **kwargs)

    def handle_exception(self, exc):
        response = super().handle_exception(exc)
        if isinstance(exc, MethodNotAllowed) and self.endpoint is not None:
            response["Allow"] = ", ".join(self._enabled_methods(self.endpoint))
        return response

    def _check_credentials(self, request, endpoint: SheetEndpoint):
        required = (
            request.method != "GET"
            or endpoint.read_requires_key
        )
        if not required:
            return None

        api_key = request.auth
        if not isinstance(api_key, ApiKey):
            return Response(
                {"detail": "Authentication credentials were not provided."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        if api_key.app_id != endpoint.app_id:
            return Response(
                {"detail": "The API key does not have access to this endpoint."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return None

    def _read_headers_rows(self, endpoint: SheetEndpoint):
        try:
            return SheetsManager.read_endpoint(endpoint)
        except SheetError as exc:
            return None, _sheet_error_response(exc)

    def get(self, request, slug: str, row_id: int | None = None):
        endpoint = self._endpoint_by_slug(slug)
        self.endpoint = endpoint
        credential_error = self._check_credentials(request, endpoint)
        if credential_error:
            return credential_error

        # Validate the row id before the Google read so an invalid request
        # never consumes a Sheets API call (order: 400 before Google).
        if row_id is not None and row_id < 2:
            return Response(
                {"detail": "The header row cannot be accessed."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        headers, rows_or_error = self._read_headers_rows(endpoint)
        if headers is None:
            return rows_or_error
        headers, rows = headers, rows_or_error

        if row_id is not None:
            row = next((item for item in rows if item["_id"] == row_id), None)
            if row is None:
                return Response({"detail": "Row not found."}, status=status.HTTP_404_NOT_FOUND)
            return Response(row)

        try:
            limit = int(request.query_params.get("limit", 100))
            offset = int(request.query_params.get("offset", 0))
        except (TypeError, ValueError):
            return Response(
                {"detail": "limit and offset must be integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        max_limit = int(getattr(settings, "SHEETS_MAX_LIMIT", 1000))
        if limit < 1 or limit > max_limit or offset < 0:
            return Response(
                {"detail": f"limit must be between 1 and {max_limit}; offset must be non-negative."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        unknown_params = [
            key
            for key in request.query_params
            if key not in ("limit", "offset") and key not in headers
        ]
        if unknown_params:
            return Response(
                {"detail": f"Unknown column(s): {', '.join(sorted(unknown_params))}. "
                           f"Valid columns: {', '.join(headers)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        filtered = rows
        for key in request.query_params:
            if key in ("limit", "offset"):
                continue
            value = request.query_params[key].casefold()
            filtered = [
                row for row in filtered
                if str(row.get(key, "")).casefold() == value
            ]

        return Response({
            "count": len(filtered),
            "results": filtered[offset:offset + limit],
        })

    def _validate_write_body(self, endpoint: SheetEndpoint, body: Any, partial: bool = False):
        if not isinstance(body, dict):
            return None, Response(
                {"detail": "Request body must be a JSON object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(body) > 200:
            return None, Response(
                {"detail": "Request body has more than 200 columns."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            import json
            body_size = len(json.dumps(body).encode("utf-8"))
        except (TypeError, ValueError):
            body_size = 0
        if body_size > 100 * 1024:
            return None, Response(
                {"detail": "Request body exceeds 100 KB."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        for value in body.values():
            if isinstance(value, str) and len(value) > 50000:
                return None, Response(
                    {"detail": "A cell value exceeds 50,000 characters."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            headers, _ = SheetsManager.read_endpoint(endpoint)
        except SheetError as exc:
            return None, _sheet_error_response(exc)
        unknown = [key for key in body if key not in headers]
        if unknown:
            return None, Response(
                {"detail": f"Unknown column(s): {', '.join(sorted(unknown))}. "
                           f"Valid columns: {', '.join(headers)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return headers, None

    def _write_lock(self, endpoint: SheetEndpoint):
        if not SheetsManager.acquire_write_lock(endpoint.spreadsheet_id):
            return Response(
                {"detail": "Spreadsheet write lock timeout. Retry the request."},
                status=status.HTTP_409_CONFLICT,
                headers={"Retry-After": "1"},
            )
        return None

    def post(self, request, slug: str):
        endpoint = self._endpoint_by_slug(slug)
        self.endpoint = endpoint
        credential_error = self._check_credentials(request, endpoint)
        if credential_error:
            return credential_error

        headers, body_error = self._validate_write_body(
            endpoint,
            request.data,
        )
        if body_error:
            return body_error
        lock_error = self._write_lock(endpoint)
        if lock_error:
            return lock_error
        try:
            values = [request.data.get(header, "") for header in headers]
            created = SheetsManager.append_row(endpoint, headers, values)
        except SheetError as exc:
            return _sheet_error_response(exc)
        finally:
            SheetsManager.release_write_lock(endpoint.spreadsheet_id)
        return Response(created, status=status.HTTP_201_CREATED)

    def put(self, request, slug: str, row_id: int):
        endpoint = self._endpoint_by_slug(slug)
        self.endpoint = endpoint
        credential_error = self._check_credentials(request, endpoint)
        if credential_error:
            return credential_error
        if row_id < 2:
            return Response(
                {"detail": "The header row cannot be modified."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        _, body_error = self._validate_write_body(endpoint, request.data, partial=True)
        if body_error:
            return body_error
        lock_error = self._write_lock(endpoint)
        if lock_error:
            return lock_error
        try:
            updated = SheetsManager.update_row(endpoint, row_id, request.data)
        except SheetError as exc:
            return _sheet_error_response(exc)
        finally:
            SheetsManager.release_write_lock(endpoint.spreadsheet_id)
        return Response(updated)

    def delete(self, request, slug: str, row_id: int):
        endpoint = self._endpoint_by_slug(slug)
        self.endpoint = endpoint
        credential_error = self._check_credentials(request, endpoint)
        if credential_error:
            return credential_error
        if row_id < 2:
            return Response(
                {"detail": "The header row cannot be deleted."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        lock_error = self._write_lock(endpoint)
        if lock_error:
            return lock_error
        try:
            SheetsManager.delete_row(endpoint, row_id)
        except SheetError as exc:
            return _sheet_error_response(exc)
        finally:
            SheetsManager.release_write_lock(endpoint.spreadsheet_id)
        return Response(status=status.HTTP_204_NO_CONTENT)

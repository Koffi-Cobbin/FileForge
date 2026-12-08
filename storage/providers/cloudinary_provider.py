"""Cloudinary provider implementation.

The module is named ``cloudinary_provider`` to avoid shadowing the
``cloudinary`` PyPI package.

Design note — why we own the HTTP connector
--------------------------------------------
``cloudinary.uploader`` creates its module-level ``_http`` connector at
*import time* by calling ``utils.get_http_connector(cloudinary.config(), ...)``.
At that moment ``cloudinary.config()`` is a blank global singleton, so the
connector is always a plain ``PoolManager`` with no proxy — regardless of
what we later pass to ``cloudinary.config(api_proxy=...)``.

FileForge is multi-tenant: each developer has their own Cloudinary credentials
(and potentially a different proxy setting).  We cannot use ``cloudinary.config()``
safely because it is a process-wide singleton — writing one tenant's credentials
would corrupt requests from another tenant.

The solution is to bypass ``cloudinary.uploader.upload()`` entirely for the
actual HTTP call and use our own per-instance urllib3 connector, built with
the correct proxy from the start.  We still use cloudinary's *pure-Python*
utilities (signing, URL building) which are stateless and safe to call from
any thread.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, BinaryIO, Mapping

import certifi
from urllib3 import PoolManager, ProxyManager

from .base import (
    BaseStorageProvider,
    DirectUploadTicket,
    ProviderConfigurationError,
    ProviderError,
    UploadResult,
)

logger = logging.getLogger(__name__)


class CloudinaryProvider(BaseStorageProvider):
    """Upload, download, and delete files in Cloudinary.

    Credentials are expected to contain either:
      * ``cloud_name``, ``api_key``, ``api_secret`` — preferred.
      * ``url`` — a ``cloudinary://api_key:api_secret@cloud_name`` URL.

    Optional:
      * ``folder``        — folder prefix prepended to uploads.
      * ``resource_type`` — ``"auto"`` (default), ``"image"``, ``"video"``,
                            or ``"raw"``.
      * ``api_proxy``     — HTTP proxy URL (required on PythonAnywhere free
                            tier, e.g. ``"http://proxy.server:3128"``).
                            Empty string / ``None`` → no proxy.
    """

    name = "cloudinary"
    supports_direct_upload = True
    supports_folders = True
    supports_collections = True

    def __init__(self, credentials: Mapping[str, Any] | None = None) -> None:
        super().__init__(credentials)
        self._cloud_name: str = ""
        self._api_key: str = ""
        self._api_secret: str = ""
        self._http: PoolManager | ProxyManager | None = None  # built lazily

    def validate_credentials(self) -> None:
        """Require either a valid ``url`` or the full triple of keys.

        Partial sets are rejected so a missing secret can never be silently
        filled in from environment defaults.
        """
        url = (self.credentials.get("url") or "").strip()
        if url:
            try:
                self._parse_cloudinary_url(url)
            except (AttributeError, ValueError):
                raise ProviderConfigurationError(
                    "Cloudinary `url` credential for this app is malformed; "
                    "expected cloudinary://api_key:api_secret@cloud_name."
                ) from None
            return

        required = ("cloud_name", "api_key", "api_secret")
        missing = [
            key
            for key in required
            if not str(self.credentials.get(key) or "").strip()
        ]
        if missing:
            raise ProviderConfigurationError(
                "Cloudinary credentials for this app are incomplete; missing: "
                f"{', '.join(missing)}. Provide cloud_name, api_key and api_secret "
                "(or a cloudinary:// url)."
            )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _parse_cloudinary_url(self, url: str) -> tuple[str, str, str]:
        """Parse ``cloudinary://key:secret@cloud`` → (cloud, key, secret)."""
        # Format: cloudinary://api_key:api_secret@cloud_name
        without_scheme = url.replace("cloudinary://", "")
        auth, cloud = without_scheme.rsplit("@", 1)
        key, secret = auth.split(":", 1)
        return cloud.strip(), key.strip(), secret.strip()

    def _ensure_credentials(self) -> None:
        if self._cloud_name:
            return  # already parsed

        url = self.credentials.get("url")
        if url:
            self._cloud_name, self._api_key, self._api_secret = (
                self._parse_cloudinary_url(url)
            )
            return

        cloud = self.credentials.get("cloud_name", "").strip()
        key = self.credentials.get("api_key", "").strip()
        secret = self.credentials.get("api_secret", "").strip()
        if not (cloud and key and secret):
            raise ProviderConfigurationError(
                "Cloudinary provider requires either `url` or "
                "`cloud_name` + `api_key` + `api_secret` in credentials."
            )
        self._cloud_name = cloud
        self._api_key = key
        self._api_secret = secret

    def _get_http(self) -> PoolManager | ProxyManager:
        """Return a per-instance urllib3 connector, created once."""
        if self._http is not None:
            return self._http

        kwargs = {"cert_reqs": "CERT_REQUIRED", "ca_certs": certifi.where()}
        proxy = (self.credentials.get("api_proxy") or "").strip()
        if proxy:
            logger.info("Cloudinary: using proxy %r", proxy)
            self._http = ProxyManager(proxy, **kwargs)
        else:
            self._http = PoolManager(**kwargs)
        return self._http

    def _resource_type(self, override: str | None = None) -> str:
        return override or self.credentials.get("resource_type") or "auto"

    def _folder(self) -> str | None:
        return self.credentials.get("folder") or None

    def _sign(self, params: dict[str, Any]) -> str:
        """Return a SHA-1 signature for ``params`` (Cloudinary v1 signing)."""
        # Sort params, concatenate as key=value pairs, append secret, SHA-1.
        to_sign = "&".join(
            f"{k}={v}"
            for k, v in sorted(params.items())
            if v not in (None, "")
        ) + self._api_secret
        return hashlib.sha1(to_sign.encode()).hexdigest()  # noqa: S324

    def _upload_url(self, resource_type: str) -> str:
        return (
            f"https://api.cloudinary.com/v1_1/{self._cloud_name}"
            f"/{resource_type}/upload"
        )

    # ------------------------------------------------------------------
    # Core CRUD
    # ------------------------------------------------------------------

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
        self._ensure_credentials()
        resource_type = self._resource_type(kwargs.get("resource_type"))
        timestamp = int(time.time())

        params: dict[str, Any] = {
            "public_id": path,
            "timestamp": timestamp,
            "overwrite": "true",
            "unique_filename": "false",
            "use_filename": "false",
        }
        
        # Use folder parameter if provided, otherwise fall back to credential-level folder
        effective_folder = folder or self._folder()
        if effective_folder:
            params["folder"] = effective_folder

        signature = self._sign(params)

        fields = {
            **{k: str(v) for k, v in params.items()},
            "api_key": self._api_key,
            "signature": signature,
        }

        # Read file bytes — cloudinary requires the full body for a
        # standard multipart upload.
        file_bytes = file.read()
        fields["file"] = (path, file_bytes, content_type or "application/octet-stream")

        http = self._get_http()
        try:
            response = http.request(
                "POST",
                self._upload_url(resource_type),
                fields=fields,
            )
        except Exception as exc:
            raise ProviderError(f"Cloudinary upload failed: {exc}") from exc

        if response.status >= 400:
            raise ProviderError(
                f"Cloudinary upload returned {response.status}: "
                f"{response.data.decode(errors='replace')}"
            )

        data = json.loads(response.data)
        return UploadResult(
            provider_file_id=data["public_id"],
            url=data.get("secure_url") or data.get("url"),
            metadata={
                "resource_type": data.get("resource_type"),
                "format": data.get("format"),
                "bytes": data.get("bytes"),
                "version": data.get("version"),
            },
        )

    def download(self, file_id: str, **kwargs: Any) -> bytes:
        url = self.get_url(file_id, **kwargs)
        http = self._get_http()
        try:
            response = http.request("GET", url)
        except Exception as exc:
            raise ProviderError(f"Cloudinary download failed: {exc}") from exc
        if response.status >= 300:
            raise ProviderError(
                f"Cloudinary download returned {response.status}"
            )
        return response.data

    def delete(self, file_id: str, **kwargs: Any) -> None:
        self._ensure_credentials()
        resource_type = self._resource_type(kwargs.get("resource_type"))
        if resource_type == "auto":
            resource_type = "image"

        timestamp = int(time.time())
        params = {"public_id": file_id, "timestamp": timestamp}
        signature = self._sign(params)

        fields = {
            "public_id": file_id,
            "timestamp": str(timestamp),
            "api_key": self._api_key,
            "signature": signature,
        }
        url = (
            f"https://api.cloudinary.com/v1_1/{self._cloud_name}"
            f"/{resource_type}/destroy"
        )
        http = self._get_http()
        try:
            response = http.request("POST", url, fields=fields)
        except Exception as exc:
            raise ProviderError(f"Cloudinary delete failed: {exc}") from exc

        data = json.loads(response.data)
        if data.get("result") not in {"ok", "not found"}:
            raise ProviderError(f"Cloudinary delete returned: {data!r}")

    def update(self, file_id: str, **kwargs: Any) -> dict[str, Any]:
        """Rename a file via the Cloudinary rename API."""
        self._ensure_credentials()
        resource_type = self._resource_type(kwargs.get("resource_type"))
        if resource_type == "auto":
            resource_type = "image"

        new_id = kwargs.get("new_public_id") or kwargs.get("name")
        if not new_id:
            raise ProviderError(
                "Cloudinary update requires `new_public_id` or `name`."
            )

        timestamp = int(time.time())
        params = {
            "from_public_id": file_id,
            "to_public_id": new_id,
            "timestamp": timestamp,
            "overwrite": "true",
        }
        signature = self._sign(params)
        fields = {
            **{k: str(v) for k, v in params.items()},
            "api_key": self._api_key,
            "signature": signature,
        }
        url = (
            f"https://api.cloudinary.com/v1_1/{self._cloud_name}"
            f"/{resource_type}/rename"
        )
        http = self._get_http()
        try:
            response = http.request("POST", url, fields=fields)
        except Exception as exc:
            raise ProviderError(f"Cloudinary update failed: {exc}") from exc

        return json.loads(response.data)

    def get_url(self, file_id: str, **kwargs: Any) -> str:
        self._ensure_credentials()
        resource_type = self._resource_type(kwargs.get("resource_type"))
        if resource_type == "auto":
            resource_type = "image"
        # Cloudinary public URL pattern — no SDK needed.
        return (
            f"https://res.cloudinary.com/{self._cloud_name}"
            f"/{resource_type}/upload/{file_id}"
        )

    # ------------------------------------------------------------------
    # Direct upload (signed multipart POST)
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
        """Return a signed POST endpoint and form fields for direct upload."""
        self._ensure_credentials()
        resource_type = self._resource_type(kwargs.get("resource_type"))
        timestamp = int(time.time())

        params: dict[str, Any] = {
            "public_id": path,
            "timestamp": timestamp,
            "overwrite": "true",
            "unique_filename": "false",
            "use_filename": "false",
        }
        
        # Use folder parameter if provided, otherwise fall back to credential-level folder
        effective_folder = folder or self._folder()
        if effective_folder:
            params["folder"] = effective_folder

        signature = self._sign(params)
        fields = {
            **{k: str(v) for k, v in params.items()},
            "api_key": self._api_key,
            "signature": signature,
        }

        return DirectUploadTicket(
            upload_url=self._upload_url(resource_type),
            method="POST",
            fields=fields,
            provider_ref={
                "public_id": path,
                "resource_type": resource_type,
                "folder": effective_folder,
            },
        )

    def finalize_direct_upload(
        self, data: Mapping[str, Any]
    ) -> UploadResult:
        """Persist provider metadata returned by Cloudinary's response."""
        public_id = data.get("public_id") or data.get("provider_file_id")
        if not public_id:
            raise ProviderError(
                "Cloudinary finalize requires `public_id`."
            )
        secure_url = data.get("secure_url") or data.get("url")
        if not secure_url:
            secure_url = self.get_url(
                public_id,
                resource_type=data.get("resource_type"),
            )
        return UploadResult(
            provider_file_id=public_id,
            url=secure_url,
            metadata={
                "resource_type": data.get("resource_type"),
                "format": data.get("format"),
                "bytes": data.get("bytes"),
                "version": data.get("version"),
            },
        )

    # ------------------------------------------------------------------
    # Admin API helper
    # ------------------------------------------------------------------

    def _admin_request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Make a signed request to the Cloudinary Admin API.

        The Admin API uses basic authentication with the API key and secret.
        """
        self._ensure_credentials()
        url = f"https://api.cloudinary.com/v1_1/{self._cloud_name}/{endpoint}"

        http = self._get_http()
        try:
            response = http.request(
                method,
                url,
                fields=params or {},
                auth=(self._api_key, self._api_secret),
            )
        except Exception as exc:
            raise ProviderError(f"Cloudinary admin API request failed: {exc}") from exc

        if response.status >= 400:
            raise ProviderError(
                f"Cloudinary admin API returned {response.status}: "
                f"{response.data.decode(errors='replace')}"
            )

        return json.loads(response.data)

    # ------------------------------------------------------------------
    # Folder operations
    # ------------------------------------------------------------------

    def list_folders(self, path: str = "", **kwargs: Any) -> list[dict[str, Any]]:
        """List folders at the given path using Cloudinary's folders API.

        Args:
            path: Parent folder path (e.g., "products/shoes"). Empty string
                  lists root folders.

        Returns:
            List of folder dicts with ``name``, ``path``, ``created_at``,
            and ``updated_at`` keys.
        """
        endpoint = f"folders/{path}" if path else "folders"
        data = self._admin_request("GET", endpoint)
        return data.get("folders", [])

    def create_folder(self, path: str, **kwargs: Any) -> dict[str, Any]:
        """Create a folder at the given path.

        Args:
            path: Folder path to create (e.g., "products/shoes/nike").

        Returns:
            Folder dict with ``name``, ``path``, ``created_at``, and
            ``updated_at`` keys.
        """
        data = self._admin_request("POST", f"folders/{path}")
        return {
            "name": data.get("name", path.split("/")[-1]),
            "path": data.get("path", path),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
        }

    def delete_folder(self, path: str, **kwargs: Any) -> None:
        """Delete a folder at the given path.

        Note: Cloudinary only allows deleting empty folders. If the folder
        contains assets, the request will fail.

        Args:
            path: Folder path to delete (e.g., "products/shoes/nike").
        """
        self._admin_request("DELETE", f"folders/{path}")

    # ------------------------------------------------------------------
    # Collection operations
    # ------------------------------------------------------------------

    def list_collections(self, **kwargs: Any) -> list[dict[str, Any]]:
        """List all collections in the Cloudinary account.

        Returns:
            List of collection dicts with ``id``, ``name``, ``description``,
            ``asset_count``, ``created_at``, and ``updated_at`` keys.
        """
        data = self._admin_request("GET", "collections")
        collections = data.get("collections", [])
        return [
            {
                "id": str(c.get("id", "")),
                "name": c.get("name", ""),
                "description": c.get("description", ""),
                "asset_count": c.get("resources_count", 0),
                "created_at": c.get("created_at"),
                "updated_at": c.get("updated_at"),
            }
            for c in collections
        ]

    def create_collection(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """Create a collection with the given name.

        Args:
            name: Collection name (e.g., "product-photos").

        Returns:
            Collection dict with ``id``, ``name``, ``description``,
            ``asset_count``, ``created_at``, and ``updated_at`` keys.
        """
        params = {"name": name}
        description = kwargs.get("description")
        if description:
            params["description"] = description

        data = self._admin_request("POST", "collections", params)
        return {
            "id": str(data.get("id", "")),
            "name": data.get("name", name),
            "description": data.get("description", ""),
            "asset_count": data.get("resources_count", 0),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
        }

    def add_to_collection(
        self, collection_id: str, file_ids: list[str], **kwargs: Any
    ) -> dict[str, Any]:
        """Add assets to a collection.

        Args:
            collection_id: The collection's numeric ID as a string.
            file_ids: List of asset public IDs to add.

        Returns:
            Updated collection dict.
        """
        params = {"public_ids": file_ids}
        data = self._admin_request(
            "POST", f"collections/{collection_id}/assets", params
        )
        return {
            "id": str(data.get("id", collection_id)),
            "name": data.get("name", ""),
            "asset_count": data.get("resources_count", 0),
        }

    def remove_from_collection(
        self, collection_id: str, file_ids: list[str], **kwargs: Any
    ) -> dict[str, Any]:
        """Remove assets from a collection.

        Args:
            collection_id: The collection's numeric ID as a string.
            file_ids: List of asset public IDs to remove.

        Returns:
            Updated collection dict.
        """
        params = {"public_ids": file_ids}
        data = self._admin_request(
            "DELETE", f"collections/{collection_id}/assets", params
        )
        return {
            "id": str(data.get("id", collection_id)),
            "name": data.get("name", ""),
            "asset_count": data.get("resources_count", 0),
        }
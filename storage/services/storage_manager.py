"""Single entry point for all storage operations.

Views and tasks must talk to this module instead of importing providers
directly. The manager is responsible for:

  * Resolving the provider class from the registry.
  * Loading the requesting app's credentials from :class:`StorageCredential`
    (never falling back to environment-level credentials).
  * Instantiating the provider, validating its credential set, and routing
    the call.
"""
from __future__ import annotations

from typing import Any, BinaryIO, Generator, Mapping

from ..models import StorageCredential
from ..providers import (
    BaseStorageProvider,
    DirectUploadTicket,
    ProviderConfigurationError,
    UploadResult,
    registry,
)


def _resolve_credentials(
    provider: str, owner: str | None
) -> dict[str, Any]:
    """Return the credentials *owner* registered for *provider*.

    FileForge is strictly bring-your-own-credentials: environment-level
    credentials are never used as a fallback for an app's storage calls.
    Every app must register a complete credential set through the
    credentials API; a missing or empty set is a configuration error.
    """
    if not owner:
        raise ProviderConfigurationError(
            f"Cannot resolve {provider!r} credentials: the request is not "
            "associated with an app owner."
        )

    try:
        cred = StorageCredential.objects.get(owner=owner, provider=provider)
    except StorageCredential.DoesNotExist:
        raise ProviderConfigurationError(
            f"No {provider!r} credentials are configured for this app. "
            "Register them via POST /api/credentials/ before using this provider."
        ) from None

    creds = {
        k: v
        for k, v in (cred.credentials or {}).items()
        if v not in (None, "")
    }
    if not creds:
        raise ProviderConfigurationError(
            f"No {provider!r} credentials are configured for this app. "
            "Register them via POST /api/credentials/ before using this provider."
        )
    return creds


def _build_provider(
    provider: str, owner: str | None
) -> BaseStorageProvider:
    if provider not in registry:
        raise ProviderConfigurationError(
            f"Unknown provider {provider!r}. Available: "
            f"{registry.names()}"
        )
    creds = _resolve_credentials(provider, owner)
    provider_cls = registry.get(provider)
    instance = provider_cls(credentials=creds)
    instance.validate_credentials()
    return instance


class StorageManager:
    """Stateless orchestrator that routes calls to the right provider."""

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------

    @staticmethod
    def list_providers() -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "supports_direct_upload": cls.supports_direct_upload,
                "supports_streaming": cls.supports_streaming,
                "supports_folders": cls.supports_folders,
                "supports_collections": cls.supports_collections,
            }
            for name, cls in sorted(registry.items())
        ]

    @staticmethod
    def has_provider(name: str) -> bool:
        return name in registry

    @staticmethod
    def check_credentials(provider: str, owner: str | None = None) -> None:
        """Validate *owner*'s credential set for *provider* without calling it.

        Raises :class:`ProviderConfigurationError` when the app has no stored
        credentials, the stored set is incomplete, or the provider does not
        exist. No network I/O is performed. Environment defaults are never
        consulted, so this method is the fail-fast guard for uploads.
        """
        _build_provider(provider, owner)

    # ------------------------------------------------------------------
    # Operations
    # ------------------------------------------------------------------

    @staticmethod
    def upload(
        file: BinaryIO,
        *,
        provider: str,
        path: str,
        owner: str | None = None,
        content_type: str | None = None,
        size: int | None = None,
        **kwargs: Any,
    ) -> UploadResult:
        return _build_provider(provider, owner).upload(
            file,
            path,
            content_type=content_type,
            size=size,
            **kwargs,
        )

    @staticmethod
    def download(
        provider: str,
        file_id: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> bytes:
        return _build_provider(provider, owner).download(file_id, **kwargs)

    @staticmethod
    def delete(
        provider: str,
        file_id: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> None:
        _build_provider(provider, owner).delete(file_id, **kwargs)

    @staticmethod
    def update(
        provider: str,
        file_id: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return _build_provider(provider, owner).update(file_id, **kwargs)

    @staticmethod
    def get_url(
        provider: str,
        file_id: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> str:
        return _build_provider(provider, owner).get_url(file_id, **kwargs)

    @staticmethod
    def generate_upload_url(
        provider: str,
        path: str,
        *,
        owner: str | None = None,
        content_type: str | None = None,
        size: int | None = None,
        **kwargs: Any,
    ) -> DirectUploadTicket:
        return _build_provider(provider, owner).generate_upload_url(
            path,
            content_type=content_type,
            size=size,
            **kwargs,
        )

    @staticmethod
    def finalize_direct_upload(
        provider: str,
        data: Mapping[str, Any],
        *,
        owner: str | None = None,
    ) -> UploadResult:
        return _build_provider(provider, owner).finalize_direct_upload(data)

    @staticmethod
    def stream(
        provider: str,
        file_id: str,
        *,
        owner: str | None = None,
        start: int = 0,
        end: int | None = None,
        **kwargs: Any,
    ) -> Generator[bytes, None, None]:
        """Yield byte chunks for *file_id*, optionally honouring a byte Range.

        Delegates to the provider's ``stream()`` method.  All providers have a
        default implementation that falls back to ``download()`` and slices the
        result; providers like Google Drive override it with a true chunked
        streaming implementation (adapted from MuseWave-Backend).
        """
        return _build_provider(provider, owner).stream(
            file_id, start=start, end=end, **kwargs
        )

    # ------------------------------------------------------------------
    # Folder operations
    # ------------------------------------------------------------------

    @staticmethod
    def list_folders(
        provider: str,
        path: str = "",
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """List folders at the given path.

        Delegates to the provider's ``list_folders()`` method. Providers
        that support folders should set ``supports_folders = True``.
        """
        return _build_provider(provider, owner).list_folders(path, **kwargs)

    @staticmethod
    def create_folder(
        provider: str,
        path: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a folder at the given path.

        Returns a dictionary with folder metadata.
        """
        return _build_provider(provider, owner).create_folder(path, **kwargs)

    @staticmethod
    def delete_folder(
        provider: str,
        path: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Delete a folder at the given path."""
        _build_provider(provider, owner).delete_folder(path, **kwargs)

    # ------------------------------------------------------------------
    # Collection operations
    # ------------------------------------------------------------------

    @staticmethod
    def list_collections(
        provider: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """List all collections.

        Delegates to the provider's ``list_collections()`` method. Providers
        that support collections should set ``supports_collections = True``.
        """
        return _build_provider(provider, owner).list_collections(**kwargs)

    @staticmethod
    def create_collection(
        provider: str,
        name: str,
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Create a collection with the given name.

        Returns a dictionary with collection metadata.
        """
        return _build_provider(provider, owner).create_collection(name, **kwargs)

    @staticmethod
    def add_to_collection(
        provider: str,
        collection_id: str,
        file_ids: list[str],
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Add files to a collection.

        Returns updated collection metadata.
        """
        return _build_provider(provider, owner).add_to_collection(
            collection_id, file_ids, **kwargs
        )

    @staticmethod
    def remove_from_collection(
        provider: str,
        collection_id: str,
        file_ids: list[str],
        *,
        owner: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Remove files from a collection.

        Returns updated collection metadata.
        """
        return _build_provider(provider, owner).remove_from_collection(
            collection_id, file_ids, **kwargs
        )

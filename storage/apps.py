"""App configuration for the storage app."""
from __future__ import annotations

from django.apps import AppConfig


class StorageConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "storage"
    verbose_name = "FileForge Storage"

    def ready(self) -> None:
        # Eager-import the registry so providers are registered at startup.
        from .providers import registry  # noqa: F401

        # Create the temp-upload directory here, not at settings-import time,
        # so it is only created when Django is actually starting up (not during
        # migrations, tests with read-only FS, or other management commands
        # that load settings without needing the directory).
        from django.conf import settings
        settings.FILEFORGE_TEMP_DIR.mkdir(parents=True, exist_ok=True)

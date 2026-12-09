"""Tests for Google Drive folder management operations."""
from unittest.mock import MagicMock, patch

from django.test import TestCase

from storage.providers import ProviderError
from storage.providers.google_drive import GoogleDriveProvider


class GoogleDriveFolderTests(TestCase):
    def setUp(self):
        self.provider = GoogleDriveProvider(
            credentials={
                "oauth2_client_id": "id",
                "oauth2_client_secret": "secret",
                "oauth2_refresh_token": "refresh",
                "folder_id": "root-folder",
            }
        )

    def test_list_folders_uses_configured_root_folder(self):
        service = MagicMock()
        service.files.return_value.list.return_value.execute.return_value = {
            "files": [
                {
                    "id": "folder-products",
                    "name": "products",
                    "createdTime": "2026-04-27T09:00:00Z",
                    "modifiedTime": "2026-04-27T09:00:00Z",
                }
            ]
        }

        with patch.object(self.provider, "_build_service", return_value=service):
            folders = self.provider.list_folders()

        self.assertEqual(
            folders,
            [
                {
                    "name": "products",
                    "path": "products",
                    "created_at": "2026-04-27T09:00:00Z",
                    "updated_at": "2026-04-27T09:00:00Z",
                }
            ],
        )
        query = service.files.return_value.list.call_args.kwargs["q"]
        self.assertIn("'root-folder' in parents", query)

    def test_create_folder_creates_path_and_returns_metadata(self):
        service = MagicMock()
        service.files.return_value.list.return_value.execute.return_value = {
            "files": []
        }
        service.files.return_value.create.return_value.execute.return_value = {
            "id": "folder-products"
        }
        service.files.return_value.get.return_value.execute.return_value = {
            "id": "folder-products",
            "name": "products",
            "createdTime": "2026-04-27T09:00:00Z",
            "modifiedTime": "2026-04-27T09:00:00Z",
        }

        with patch.object(self.provider, "_build_service", return_value=service):
            folder = self.provider.create_folder("products")

        self.assertEqual(
            folder,
            {
                "name": "products",
                "path": "products",
                "created_at": "2026-04-27T09:00:00Z",
                "updated_at": "2026-04-27T09:00:00Z",
            },
        )
        service.files.return_value.create.assert_called_once()

    def test_delete_folder_resolves_path_to_folder_id(self):
        service = MagicMock()
        service.files.return_value.list.return_value.execute.return_value = {
            "files": [{"id": "folder-products", "name": "products"}]
        }

        with patch.object(self.provider, "_build_service", return_value=service):
            self.provider.delete_folder("products")

        service.files.return_value.delete.assert_called_once_with(
            fileId="folder-products", supportsAllDrives=True
        )

    def test_list_folders_missing_path_raises_provider_error(self):
        service = MagicMock()
        service.files.return_value.list.return_value.execute.return_value = {
            "files": []
        }

        with patch.object(self.provider, "_build_service", return_value=service):
            with self.assertRaises(ProviderError):
                self.provider.list_folders("missing")

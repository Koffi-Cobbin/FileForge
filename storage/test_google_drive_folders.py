"""Tests for Google Drive folder management operations."""
from unittest.mock import MagicMock, patch

from django.test import TestCase

from storage.providers import ProviderError
from storage.providers.google_drive import GoogleDriveProvider


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    return response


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
        response = _response(
            {
                "files": [
                    {
                        "id": "folder-products",
                        "name": "products",
                        "createdTime": "2026-04-27T09:00:00Z",
                        "modifiedTime": "2026-04-27T09:00:00Z",
                    }
                ]
            }
        )

        with patch.object(self.provider, "_drive_request", return_value=response) as req:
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
        args, kwargs = req.call_args
        self.assertEqual(args, ("GET", "/files"))
        self.assertIn("'root-folder' in parents", kwargs["params"]["q"])

    def test_create_folder_creates_path_and_returns_metadata(self):
        responses = [
            _response({"files": []}),
            _response({"id": "folder-products"}),
            _response(
                {
                    "id": "folder-products",
                    "name": "products",
                    "createdTime": "2026-04-27T09:00:00Z",
                    "modifiedTime": "2026-04-27T09:00:00Z",
                }
            ),
        ]

        with patch.object(
            self.provider, "_drive_request", side_effect=responses
        ) as req:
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
        create_call = req.call_args_list[1]
        self.assertEqual(create_call.args, ("POST", "/files"))
        self.assertEqual(create_call.kwargs["json"]["parents"], ["root-folder"])

    def test_delete_folder_resolves_path_to_folder_id(self):
        responses = [
            _response({"files": [{"id": "folder-products", "name": "products"}]}),
            _response({}),
        ]

        with patch.object(self.provider, "_drive_request", side_effect=responses) as req:
            self.provider.delete_folder("products")

        delete_call = req.call_args_list[-1]
        self.assertEqual(delete_call.args, ("DELETE", "/files/folder-products"))
        self.assertEqual(delete_call.kwargs["params"], {"supportsAllDrives": "true"})

    def test_list_folders_missing_path_raises_provider_error(self):
        with patch.object(
            self.provider, "_drive_request", return_value=_response({"files": []})
        ):
            with self.assertRaises(ProviderError):
                self.provider.list_folders("missing")

"""Tests for the storage data plane's rendering contract."""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APITestCase

from fileforge.renderers import ReadOnlyBrowsableAPIRenderer
from fileforge_auth.models import ApiKey, App, DeveloperUser
from storage import views as storage_views
from storage.models import File, StorageCredential
from storage.providers import ProviderConfigurationError
from storage.services import StorageManager


BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,*/*;q=0.8"
)

# Every view mounted under /api/ (see storage/urls.py). The /auth/ provider
# views deliberately keep the stock browsable API and are not in this list.
DATA_PLANE_VIEWS = [
    storage_views.FileListCreateView,
    storage_views.FileDetailView,
    storage_views.DirectUploadInitView,
    storage_views.DirectUploadCompleteView,
    storage_views.ProviderListView,
    storage_views.StorageCredentialListCreateView,
    storage_views.StorageCredentialDetailView,
    storage_views.HealthView,
    storage_views.FileStreamView,
    storage_views.FolderListCreateView,
    storage_views.FolderDetailView,
    storage_views.CollectionListCreateView,
    storage_views.CollectionDetailView,
    storage_views.CollectionAssetsView,
]


class DataPlaneRendererTests(APITestCase):
    def setUp(self):
        self.developer = DeveloperUser.objects.create_user(
            email="storage-renderer@example.com",
            password="StrongPass123!",
        )
        self.app = App.objects.create(developer=self.developer, name="Renderer App")
        self.key, self.raw_key = ApiKey.create_for_app(self.app, "renderer")

    def test_all_data_plane_views_offer_read_only_browsable_api(self):
        """Every /api/ view renders HTML for browsers, but never forms.

        The write forms cannot send the ``Authorization: Bearer ffk_...``
        header writes require, so they advertise an access path that always
        401s.  JSON still comes first so non-browser clients continue to get
        the machine-readable response.
        """
        for view in DATA_PLANE_VIEWS:
            with self.subTest(view=view.__name__):
                self.assertEqual(
                    view.renderer_classes,
                    [JSONRenderer, ReadOnlyBrowsableAPIRenderer],
                )

    def test_health_browser_accept_returns_read_only_html(self):
        response = self.client.get("/api/health/", HTTP_ACCEPT=BROWSER_ACCEPT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/html", response["Content-Type"])
        self.assertIn(b"<html", response.content)
        self.assertNotIn(b"<form", response.content)
        self.assertNotIn(b"Raw data", response.content)

    def test_providers_browser_accept_returns_read_only_html_without_auth(self):
        response = self.client.get("/api/providers/", HTTP_ACCEPT=BROWSER_ACCEPT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/html", response["Content-Type"])
        self.assertIn(b"<html", response.content)
        self.assertNotIn(b"<form", response.content)
        self.assertNotIn(b"Raw data", response.content)

    def test_providers_json_is_public(self):
        response = self.client.get("/api/providers/", HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        providers = response.json()["providers"]
        names = {provider["name"] for provider in providers}
        self.assertIn("google_drive", names)
        self.assertIn("cloudinary", names)

    def test_json_accept_still_returns_json(self):
        response = self.client.get("/api/health/", HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("application/json", response["Content-Type"])


# ===========================================================================
# Strict bring-your-own-credentials (no environment fallback)
# ===========================================================================

class CredentialResolutionTests(TestCase):
    """``StorageManager`` must only ever use an app's own credentials."""

    def setUp(self):
        self.developer = DeveloperUser.objects.create_user(
            email="strict-creds@example.com", password="StrongPass123!"
        )
        self.app = App.objects.create(developer=self.developer, name="Strict App")
        self.owner = self.app.owner_slug

    def _store(self, provider, credentials):
        return StorageCredential.objects.create(
            owner=self.owner, provider=provider, credentials=credentials
        )

    def test_missing_credentials_are_rejected(self):
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("cloudinary", self.owner)

    def test_owner_is_required(self):
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("cloudinary", None)

    @override_settings(
        FILEFORGE_PROVIDER_ENV_CREDENTIALS={
            "cloudinary": {
                "cloud_name": "env-cloud",
                "api_key": "env-key",
                "api_secret": "env-secret",
            },
        }
    )
    def test_environment_credentials_are_not_a_fallback(self):
        with self.assertRaises(ProviderConfigurationError) as ctx:
            StorageManager.check_credentials("cloudinary", self.owner)
        self.assertIn("No 'cloudinary' credentials", str(ctx.exception))

    def test_other_apps_credentials_are_not_used(self):
        StorageCredential.objects.create(
            owner="app_someoneelsexxxx",
            provider="cloudinary",
            credentials={
                "cloud_name": "theirs",
                "api_key": "their-key",
                "api_secret": "their-secret",
            },
        )
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("cloudinary", self.owner)

    def test_complete_cloudinary_credentials_pass(self):
        self._store(
            "cloudinary",
            {"cloud_name": "c", "api_key": "k", "api_secret": "s"},
        )
        StorageManager.check_credentials("cloudinary", self.owner)  # no raise

    def test_cloudinary_url_credentials_pass(self):
        self._store("cloudinary", {"url": "cloudinary://key:secret@cloud"})
        StorageManager.check_credentials("cloudinary", self.owner)  # no raise

    def test_malformed_cloudinary_url_is_rejected(self):
        self._store("cloudinary", {"url": "cloudinary://not-a-valid-url"})
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("cloudinary", self.owner)

    def test_partial_cloudinary_credentials_are_rejected(self):
        self._store("cloudinary", {"cloud_name": "c", "api_key": "k"})
        with self.assertRaises(ProviderConfigurationError) as ctx:
            StorageManager.check_credentials("cloudinary", self.owner)
        self.assertIn("api_secret", str(ctx.exception))

    def test_complete_google_oauth_credentials_pass(self):
        self._store(
            "google_drive",
            {
                "oauth2_client_id": "id",
                "oauth2_client_secret": "secret",
                "oauth2_refresh_token": "refresh",
            },
        )
        StorageManager.check_credentials("google_drive", self.owner)  # no raise

    def test_partial_google_oauth_credentials_are_rejected(self):
        self._store("google_drive", {"oauth2_client_id": "id"})
        with self.assertRaises(ProviderConfigurationError) as ctx:
            StorageManager.check_credentials("google_drive", self.owner)
        self.assertIn("oauth2_client_secret", str(ctx.exception))
        self.assertIn("oauth2_refresh_token", str(ctx.exception))

    def test_google_service_account_passes(self):
        self._store(
            "google_drive",
            {"service_account_json": '{"type": "service_account"}'},
        )
        StorageManager.check_credentials("google_drive", self.owner)  # no raise

    def test_google_service_account_invalid_json_is_rejected(self):
        self._store("google_drive", {"service_account_json": "not-json"})
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("google_drive", self.owner)

    def test_google_service_account_missing_file_is_rejected(self):
        self._store(
            "google_drive",
            {"service_account_file": "does-not-exist.json"},
        )
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("google_drive", self.owner)

    def test_google_with_no_auth_mode_is_rejected(self):
        self._store("google_drive", {"folder_id": "folder-123"})
        with self.assertRaises(ProviderConfigurationError):
            StorageManager.check_credentials("google_drive", self.owner)


class StrictCredentialUploadTests(APITestCase):
    """Upload endpoints must fail fast when credentials are missing."""

    def setUp(self):
        self.developer = DeveloperUser.objects.create_user(
            email="strict-upload@example.com", password="StrongPass123!"
        )
        self.app = App.objects.create(developer=self.developer, name="Upload App")
        self.key, self.raw = ApiKey.create_for_app(self.app, "strict")
        self.owner = self.app.owner_slug

    def _small_file(self, name="test.txt", content=b"hello"):
        return SimpleUploadedFile(name, content, content_type="text/plain")

    def _bearer(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {self.raw}"}

    def _upload(self, **extra):
        data = {"file": self._small_file(), "provider": "cloudinary"}
        data.update(extra)
        return self.client.post(
            reverse("file-list"),
            data,
            format="multipart",
            **self._bearer(),
        )

    def _store(self, provider, credentials, owner=None):
        return StorageCredential.objects.create(
            owner=owner or self.owner,
            provider=provider,
            credentials=credentials,
        )

    def test_upload_without_credentials_returns_400(self):
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("No 'cloudinary' credentials", resp.data["detail"])
        self.assertEqual(File.objects.count(), 0)

    @patch("storage.views.async_task")
    @override_settings(
        FILEFORGE_PROVIDER_ENV_CREDENTIALS={
            "cloudinary": {
                "cloud_name": "env-cloud",
                "api_key": "env-key",
                "api_secret": "env-secret",
            },
        }
    )
    def test_upload_never_uses_environment_credentials(self, mock_task):
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(File.objects.count(), 0)
        mock_task.assert_not_called()

    def test_partial_credentials_return_400(self):
        self._store("cloudinary", {"cloud_name": "c", "api_key": "k"})
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("api_secret", resp.data["detail"])
        self.assertEqual(File.objects.count(), 0)

    def test_credentials_are_isolated_per_app(self):
        other = App.objects.create(developer=self.developer, name="Other App")
        self._store(
            "cloudinary",
            {"cloud_name": "c", "api_key": "k", "api_secret": "s"},
            owner=other.owner_slug,
        )
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(File.objects.count(), 0)

    @patch("storage.views.async_task")
    def test_complete_credentials_are_accepted(self, mock_task):
        self._store(
            "cloudinary",
            {"cloud_name": "c", "api_key": "k", "api_secret": "s"},
        )
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp.data["status"], "pending")
        mock_task.assert_called_once()

    def test_direct_upload_without_credentials_returns_400(self):
        resp = self.client.post(
            reverse("file-direct-upload-init"),
            {"name": "big.bin", "provider": "cloudinary", "size": 10},
            format="json",
            **self._bearer(),
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("No 'cloudinary' credentials", resp.data["detail"])
        self.assertEqual(File.objects.count(), 0)


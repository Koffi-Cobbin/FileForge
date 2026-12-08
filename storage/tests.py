"""Tests for the storage data plane's rendering contract."""
from rest_framework import status
from rest_framework.renderers import JSONRenderer
from rest_framework.test import APITestCase

from fileforge.renderers import ReadOnlyBrowsableAPIRenderer
from fileforge_auth.models import ApiKey, App, DeveloperUser
from storage import views as storage_views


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

    def test_authenticated_browser_accept_returns_read_only_html(self):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.raw_key}")
        response = self.client.get("/api/providers/", HTTP_ACCEPT=BROWSER_ACCEPT)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/html", response["Content-Type"])
        self.assertIn(b"<html", response.content)
        self.assertNotIn(b"<form", response.content)
        self.assertNotIn(b"Raw data", response.content)

    def test_json_accept_still_returns_json(self):
        response = self.client.get("/api/health/", HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("application/json", response["Content-Type"])

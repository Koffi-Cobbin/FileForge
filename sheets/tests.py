from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase
from rest_framework import status

from fileforge_auth.models import ApiKey, App, DeveloperUser
from .models import SheetEndpoint
from .services.sheets_manager import SheetError, SheetsManager


CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "sheets-tests",
    }
}


@override_settings(CACHES=CACHES)
class SheetsManagementTests(APITestCase):
    def setUp(self):
        self.developer = DeveloperUser.objects.create_user(
            email="sheets@example.com",
            password="StrongPass123!",
        )
        self.other = DeveloperUser.objects.create_user(
            email="other@example.com",
            password="StrongPass123!",
        )
        self.app = App.objects.create(
            developer=self.developer,
            name="Sheets App",
        )
        self.other_app = App.objects.create(
            developer=self.other,
            name="Other App",
        )
        cache.clear()
        self.client.force_authenticate(user=self.developer)

    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_public_endpoint(self, validate_access):
        validate_access.return_value = (
            ["Name", "Age"],
            [{"_id": 2, "Name": "Ada", "Age": "36"}],
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Team Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/abc123/edit",
                "tab_name": "People",
                "is_public_sheet": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["slug"], "team-sheet")
        self.assertTrue(response.data["endpoint_url"].endswith("/api/sheets/team-sheet/"))

    def test_bad_sheet_url(self):
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Bad Sheet",
                "sheet_url": "https://example.com/not-a-sheet",
                "tab_name": "People",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("sheets.views.SheetsManager.validate_access")
    def test_slug_collision(self, validate_access):
        SheetEndpoint.objects.create(
            app=self.app,
            name="Team Sheet",
            slug="team-sheet",
            spreadsheet_id="existing",
            tab_name="People",
        )
        validate_access.return_value = (["Name"], [])
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Team Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/new123/edit",
                "tab_name": "People",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["slug"], "team-sheet-2")

    def test_cross_developer_cannot_access_endpoint(self):
        endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="Private",
            slug="private",
            spreadsheet_id="abc",
            tab_name="Sheet1",
        )
        self.client.force_authenticate(user=self.other)
        for method, url in (
            ("get", f"/auth/apps/{self.app.pk}/sheets/"),
            ("get", f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/"),
            ("patch", f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/"),
            ("delete", f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/"),
        ):
            response = getattr(self.client, method)(url, {"name": "Changed"} if method in ("patch",) else None, format="json")
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch("sheets.views.SheetsManager.invalidate_endpoint")
    def test_patch_method_flags_and_delete_cache(self, invalidate):
        endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="Private",
            slug="private",
            spreadsheet_id="abc",
            tab_name="Sheet1",
        )
        response = self.client.patch(
            f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/",
            {
                "allow_post": True,
                "allow_put": True,
                "allow_delete": True,
                "slug": "changed",
                "app": self.other_app.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        endpoint.refresh_from_db()
        self.assertTrue(endpoint.allow_post)
        self.assertTrue(endpoint.allow_put)
        self.assertTrue(endpoint.allow_delete)
        self.assertEqual(endpoint.slug, "private")
        self.assertEqual(endpoint.app, self.app)

        response = self.client.delete(
            f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/"
        )
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        invalidate.assert_called()

    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_private_endpoint(self, validate_access):
        validate_access.return_value = (
            ["Name", "Age"],
            [{"_id": 2, "Name": "Ada", "Age": "36"}],
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Private Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/private123/edit",
                "tab_name": "People",
                "is_public_sheet": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertFalse(response.data["is_public_sheet"])

    @patch("sheets.views.SheetsManager.get_service_account_email", return_value="svc@example.com")
    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_inaccessible_private_sheet_includes_email(self, validate_access, _get_email):
        validate_access.side_effect = SheetError(
            "Google Sheets returned access or not-found information.",
            status_code=502,
            google_status=403,
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Private Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/private123/edit",
                "tab_name": "People",
                "is_public_sheet": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("svc@example.com", response.data["detail"])
        self.assertIn("Share it with", response.data["detail"])

    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_too_large_returns_413(self, validate_access):
        validate_access.side_effect = SheetError(
            "The sheet has more than 10,000 rows.",
            status_code=413,
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Big Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/big123/edit",
                "tab_name": "People",
                "is_public_sheet": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_timeout_returns_504(self, validate_access):
        validate_access.side_effect = SheetError(
            "Google Sheets timed out.",
            status_code=504,
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Slow Sheet",
                "sheet_url": "https://docs.google.com/spreadsheets/d/slow123/edit",
                "tab_name": "People",
                "is_public_sheet": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_504_GATEWAY_TIMEOUT)

    @patch("sheets.views.SheetsManager.validate_access")
    def test_create_duplicate_headers_returns_400(self, validate_access):
        validate_access.side_effect = SheetError(
            "Duplicate header names are not allowed: Name",
            status_code=400,
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": "Duplicate Headers",
                "sheet_url": "https://docs.google.com/spreadsheets/d/dup123/edit",
                "tab_name": "People",
                "is_public_sheet": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Duplicate header names", response.data["detail"])

    @patch("sheets.views.SheetsManager.invalidate_endpoint")
    @patch("sheets.views.SheetsManager.validate_access", return_value=(["Name"], []))
    def test_patch_tab_change_revalidates_and_invalidates_cache(self, validate_access, invalidate):
        endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="Private",
            slug="private",
            spreadsheet_id="abc",
            tab_name="Old",
            is_public_sheet=False,
        )
        response = self.client.patch(
            f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/",
            {"tab_name": "New"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        validate_access.assert_called_once()
        invalidate.assert_called_once()

    @patch("sheets.views.SheetsManager.get_service_account_email", return_value="svc@example.com")
    @patch("sheets.views.SheetsManager.validate_access")
    def test_patch_tab_change_failure_reverts(self, validate_access, _get_email):
        validate_access.side_effect = SheetError(
            "Google Sheets returned access or not-found information.",
            status_code=502,
            google_status=403,
        )
        endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="Private",
            slug="private",
            spreadsheet_id="abc",
            tab_name="Old",
            is_public_sheet=False,
        )
        response = self.client.patch(
            f"/auth/apps/{self.app.pk}/sheets/{endpoint.pk}/",
            {"tab_name": "New"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("svc@example.com", response.data["detail"])
        endpoint.refresh_from_db()
        self.assertEqual(endpoint.tab_name, "Old")

    @patch("sheets.views.SheetsManager.get_service_account_email", return_value="svc@example.com")
    def test_service_account_email(self, _get_email):
        response = self.client.get(
            f"/auth/apps/{self.app.pk}/sheets/service-account/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"email": "svc@example.com"})

    @patch("sheets.views.SheetsManager.validate_access", return_value=(["Name"], []))
    def test_long_name_collision_keeps_slug_within_limit(self, _validate):
        long_name = "A" * 100
        SheetEndpoint.objects.create(
            app=self.app,
            name=long_name,
            slug="a" * 50,
            spreadsheet_id="x",
            tab_name="S",
        )
        response = self.client.post(
            f"/auth/apps/{self.app.pk}/sheets/",
            {
                "name": long_name,
                "sheet_url": "https://docs.google.com/spreadsheets/d/long123/edit",
                "tab_name": "People",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertLessEqual(len(response.data["slug"]), 50)
        self.assertTrue(response.data["slug"].endswith("-2"))


@override_settings(CACHES=CACHES)
class SheetsDataTests(APITestCase):
    def setUp(self):
        self.developer = DeveloperUser.objects.create_user(
            email="consumer@example.com",
            password="StrongPass123!",
        )
        self.other_developer = DeveloperUser.objects.create_user(
            email="consumer-other@example.com",
            password="StrongPass123!",
        )
        self.app = App.objects.create(developer=self.developer, name="Owner")
        self.other_app = App.objects.create(developer=self.other_developer, name="Other")
        self.key, self.raw_key = ApiKey.create_for_app(self.app, "default")
        self.other_key, self.other_raw_key = ApiKey.create_for_app(self.other_app, "other")
        self.endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="People",
            slug="people",
            spreadsheet_id="abc",
            tab_name="Sheet1",
            is_public_sheet=True,
            allow_get=True,
            allow_post=False,
            allow_put=False,
            allow_delete=False,
            read_requires_key=False,
        )
        cache.clear()

    def auth(self, raw_key):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw_key}")

    @staticmethod
    def _allow_methods(response):
        """Parse an Allow header into a set of method names."""
        return {m.strip() for m in response.get("Allow", "").split(",") if m.strip()}

    @patch("sheets.views.SheetsManager.read_endpoint")
    def test_public_get_pagination_and_filter(self, read_endpoint):
        read_endpoint.return_value = (
            ["Name", "Age"],
            [
                {"_id": 2, "Name": "Ada", "Age": "36"},
                {"_id": 3, "Name": "Grace", "Age": "40"},
            ],
        )
        response = self.client.get("/api/sheets/people/?limit=1&offset=1")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(response.data["results"][0]["Name"], "Grace")

        response = self.client.get("/api/sheets/people/?Name=ada")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 1)

    def test_keyed_get_requires_owner_key(self):
        self.endpoint.read_requires_key = True
        self.endpoint.save(update_fields=["read_requires_key"])
        response = self.client.get("/api/sheets/people/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self.auth(self.other_raw_key)
        response = self.client.get("/api/sheets/people/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.auth(self.raw_key)
        with patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name"], [{"_id": 2, "Name": "Ada"}])):
            response = self.client.get("/api/sheets/people/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @patch("sheets.views.SheetsManager.read_endpoint")
    def test_post_checks_flag_key_and_validation(self, read_endpoint):
        read_endpoint.return_value = (["Name", "Age"], [])

        response = self.client.post(
            "/api/sheets/people/",
            {"Name": "Ada"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

        self.endpoint.allow_post = True
        self.endpoint.save(update_fields=["allow_post"])
        response = self.client.post(
            "/api/sheets/people/",
            {"Name": "Ada"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        self.auth(self.other_raw_key)
        response = self.client.post(
            "/api/sheets/people/",
            {"Name": "Ada"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.auth(self.raw_key)
        response = self.client.post(
            "/api/sheets/people/",
            {"Unknown": "Ada"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("sheets.views.SheetsManager.read_endpoint")
    def test_header_row_protected(self, read_endpoint):
        read_endpoint.return_value = (["Name"], [{"_id": 2, "Name": "Ada"}])
        self.endpoint.allow_put = True
        self.endpoint.allow_delete = True
        self.endpoint.save(update_fields=["allow_put", "allow_delete"])
        self.auth(self.raw_key)

        response = self.client.put(
            "/api/sheets/people/1/",
            {"Name": "Changed"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.delete("/api/sheets/people/1/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_inactive_endpoint_is_404(self):
        self.endpoint.is_active = False
        self.endpoint.save(update_fields=["is_active"])
        response = self.client.get("/api/sheets/people/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name", "Age"], []))
    @patch("sheets.views.SheetsManager.append_row", return_value={"_id": 2, "Name": "Ada", "Age": ""})
    def test_post_success_with_owner_key(self, append_row, _read_endpoint):
        self.endpoint.allow_post = True
        self.endpoint.save(update_fields=["allow_post"])
        self.auth(self.raw_key)
        response = self.client.post(
            "/api/sheets/people/", {"Name": "Ada"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["_id"], 2)
        append_row.assert_called_once()
        self.assertEqual(append_row.call_args.args[1], ["Name", "Age"])
        self.assertEqual(append_row.call_args.args[2], ["Ada", ""])

    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name", "Age"], []))
    @patch("sheets.views.SheetsManager.update_row", return_value={"_id": 2, "Name": "Ada", "Age": "37"})
    def test_put_success_is_partial(self, update_row, _read_endpoint):
        self.endpoint.allow_put = True
        self.endpoint.save(update_fields=["allow_put"])
        self.auth(self.raw_key)
        response = self.client.put(
            "/api/sheets/people/2/", {"Age": "37"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["Age"], "37")
        self.assertEqual(update_row.call_args.args[2], {"Age": "37"})

    @patch("sheets.views.SheetsManager.delete_row", return_value=None)
    def test_delete_success(self, delete_row):
        self.endpoint.allow_delete = True
        self.endpoint.save(update_fields=["allow_delete"])
        self.auth(self.raw_key)
        response = self.client.delete("/api/sheets/people/2/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        delete_row.assert_called_once()

    def test_put_and_delete_require_flags(self):
        self.auth(self.raw_key)
        for method, payload in (("put", {"Name": "x"}), ("delete", None)):
            response = getattr(self.client, method)(
                "/api/sheets/people/2/", payload, format="json"
            )
            self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_put_and_delete_require_key(self):
        self.endpoint.allow_put = True
        self.endpoint.allow_delete = True
        self.endpoint.save(update_fields=["allow_put", "allow_delete"])
        for method, payload in (("put", {"Name": "x"}), ("delete", None)):
            response = getattr(self.client, method)(
                "/api/sheets/people/2/", payload, format="json"
            )
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_put_and_delete_reject_other_app_key(self):
        self.endpoint.allow_put = True
        self.endpoint.allow_delete = True
        self.endpoint.save(update_fields=["allow_put", "allow_delete"])
        self.auth(self.other_raw_key)
        for method, payload in (("put", {"Name": "x"}), ("delete", None)):
            response = getattr(self.client, method)(
                "/api/sheets/people/2/", payload, format="json"
            )
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name"], [{"_id": 2, "Name": "Ada"}]))
    def test_pagination_bounds(self, _read):
        for query in ("limit=0", "limit=1001", "offset=-1", "limit=abc"):
            response = self.client.get(f"/api/sheets/people/?{query}")
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name"], [{"_id": 2, "Name": "Ada"}]))
    def test_unknown_column_returns_400(self, _read):
        response = self.client.get("/api/sheets/people/?Nope=x")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Valid columns: Name", response.data["detail"])

    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name"], [{"_id": 2, "Name": "Ada"}]))
    def test_single_row_fetch_and_404(self, _read):
        response = self.client.get("/api/sheets/people/2/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["Name"], "Ada")
        response = self.client.get("/api/sheets/people/99/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @patch("sheets.views.SheetsManager.read_endpoint")
    def test_header_row_does_not_call_google(self, read_endpoint):
        response = self.client.get("/api/sheets/people/1/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        read_endpoint.assert_not_called()

    def test_revoked_key_returns_401(self):
        self.endpoint.allow_post = True
        self.endpoint.save(update_fields=["allow_post"])
        self.key.is_active = False
        self.key.save(update_fields=["is_active"])
        self.auth(self.raw_key)
        response = self.client.post(
            "/api/sheets/people/", {"Name": "Ada"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_disabled_method_405_before_invalid_key(self):
        # allow_post is False, so the method check must win over the revoked
        # key's 401 (order: 405 before 401).
        self.key.is_active = False
        self.key.save(update_fields=["is_active"])
        self.auth(self.raw_key)
        response = self.client.post(
            "/api/sheets/people/", {"Name": "Ada"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        allow = response.get("Allow", "")
        # Only the methods enabled on the endpoint may be advertised.
        self.assertIn("GET", allow)
        self.assertNotIn("POST", allow)

    def test_405_allow_header_lists_exactly_enabled_methods(self):
        """Regression: DRF's default Allow header lists every method the view
        implements (including HEAD/OPTIONS) and finalize_response overwrites the
        endpoint-specific value set in handle_exception(). A 405 must advertise
        exactly the methods enabled on the endpoint, in canonical order.

        Disabling each flag in turn proves the header tracks all four flags
        rather than matching one hand-tuned scenario, and the explicit HEAD/
        OPTIONS checks pin the original failure mode.
        """
        order = ["GET", "POST", "PUT", "DELETE"]
        calls = {
            "GET": lambda: self.client.get("/api/sheets/people/"),
            "POST": lambda: self.client.post("/api/sheets/people/", {}, format="json"),
            "PUT": lambda: self.client.put("/api/sheets/people/", {}, format="json"),
            "DELETE": lambda: self.client.delete("/api/sheets/people/"),
        }

        for disabled in order:
            enabled = [m for m in order if m != disabled]
            for flag in order:
                setattr(self.endpoint, f"allow_{flag.lower()}", flag != disabled)
            self.endpoint.save(
                update_fields=[f"allow_{m.lower()}" for m in order]
            )

            with self.subTest(disabled=disabled):
                response = calls[disabled]()
                self.assertEqual(
                    response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED
                )
                allow = self._allow_methods(response)
                # Exact set: nothing missing, nothing extra.
                self.assertEqual(allow, set(enabled))
                # Pin the specific leak the view used to have.
                self.assertNotIn("HEAD", allow)
                self.assertNotIn("OPTIONS", allow)
                # Canonical ordering from _enabled_methods.
                self.assertEqual(response.get("Allow"), ", ".join(enabled))

    @patch(
        "sheets.views.SheetsManager.read_endpoint",
        return_value=(["Name"], [{"_id": 2, "Name": "Ada"}]),
    )
    def test_browser_accept_returns_read_only_html_without_forms(self, _read):
        """Browsers should get the readable DRF page, but no forms.

        Writes need an Authorization header the rendered form cannot send, so
        the forms imply an access path that always fails with 401.  The page
        itself is useful documentation and should still show the response.
        """
        response = self.client.get(
            "/api/sheets/people/",
            HTTP_ACCEPT=(
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,*/*;q=0.8"
            ),
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("text/html", response["Content-Type"])
        self.assertIn(b"<html", response.content)
        self.assertIn(b"Ada", response.content)
        self.assertNotIn(b"<form", response.content)
        self.assertNotIn(b"Raw data", response.content)

    @patch(
        "sheets.views.SheetsManager.read_endpoint",
        return_value=(["Name"], [{"_id": 2, "Name": "Ada"}]),
    )
    def test_json_accept_returns_json(self, _read):
        response = self.client.get(
            "/api/sheets/people/",
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("application/json", response["Content-Type"])
        self.assertEqual(response.data["count"], 1)

    @patch("sheets.views.SheetsManager.read_endpoint")
    def test_google_error_mapping(self, read_endpoint):
        for error_status in (502, 503, 504):
            read_endpoint.side_effect = SheetError(
                "Google error", status_code=error_status
            )
            response = self.client.get("/api/sheets/people/")
            self.assertEqual(response.status_code, error_status)

    @override_settings(SHEETS_ANON_RATE="1/min")
    @patch("sheets.views.SheetsManager.read_endpoint", return_value=(["Name"], []))
    def test_throttle_returns_429_with_retry_after(self, _read):
        cache.clear()
        first = self.client.get("/api/sheets/people/")
        second = self.client.get("/api/sheets/people/")
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIsNotNone(second.get("Retry-After"))

    def test_inactive_endpoint_returns_404_before_method_check(self):
        self.endpoint.is_active = False
        self.endpoint.save(update_fields=["is_active"])
        response = self.client.post(
            "/api/sheets/people/", {"Name": "Ada"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


@override_settings(CACHES=CACHES)
class SheetsManagerTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.developer = DeveloperUser.objects.create_user(
            email="manager@example.com",
            password="StrongPass123!",
        )
        self.app = App.objects.create(developer=self.developer, name="Manager")
        self.endpoint = SheetEndpoint.objects.create(
            app=self.app,
            name="People",
            slug="people-manager",
            spreadsheet_id="abc",
            tab_name="Sheet 1",
            is_public_sheet=True,
        )

    def test_validate_headers_rejects_blank(self):
        with self.assertRaises(SheetError) as ctx:
            SheetsManager.validate_headers([["", "Name"]])
        self.assertEqual(ctx.exception.status_code, status.HTTP_400_BAD_REQUEST)

    def test_validate_headers_rejects_duplicates(self):
        with self.assertRaises(SheetError) as ctx:
            SheetsManager.validate_headers([["Name", "Name"]])
        self.assertEqual(ctx.exception.status_code, status.HTTP_400_BAD_REQUEST)

    def test_validate_headers_pads_short_rows(self):
        headers, rows = SheetsManager.validate_headers(
            [["Name", "Age"], ["Ada"]]
        )
        self.assertEqual(headers, ["Name", "Age"])
        self.assertEqual(rows, [["Name", "Age"], ["Ada", ""]])

    def test_validate_headers_allows_10000_data_rows(self):
        values = [["Name"]] + [["x"]] * 10000
        _headers, rows = SheetsManager.validate_headers(values)
        self.assertEqual(len(rows), 10001)
        with self.assertRaises(SheetError) as ctx:
            SheetsManager.validate_headers(values + [["x"]])
        self.assertEqual(ctx.exception.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

    def test_transport_timeout_maps_to_504(self):
        with self.assertRaises(SheetError) as ctx:
            SheetsManager._raise_transport_error(TimeoutError(), "read")
        self.assertEqual(ctx.exception.status_code, status.HTTP_504_GATEWAY_TIMEOUT)

    def test_transport_error_maps_to_502(self):
        with self.assertRaises(SheetError) as ctx:
            SheetsManager._raise_transport_error(ConnectionError(), "read")
        self.assertEqual(ctx.exception.status_code, status.HTTP_502_BAD_GATEWAY)

    @patch("sheets.services.sheets_manager.requests.get")
    def test_public_csv_parsing(self, get):
        get.return_value = MagicMock(
            status_code=200,
            ok=True,
            text="Name,Age\nAda,36\n",
        )
        headers, rows = SheetsManager.read_public_csv("abc", "People")
        self.assertEqual(headers, ["Name", "Age"])
        self.assertEqual(rows, [{"_id": 2, "Name": "Ada", "Age": "36"}])

    def test_private_read_quotes_tab_name(self):
        service = MagicMock()
        values = service.spreadsheets.return_value.values.return_value
        values.get.return_value.execute.return_value = {
            "values": [["Name"], ["Ada"]]
        }
        with patch.object(SheetsManager, "_sheets_service", return_value=service):
            headers, _rows = SheetsManager.read_private("abc", "Sheet 1")
        self.assertEqual(headers, ["Name"])
        values.get.assert_called_once_with(
            spreadsheetId="abc", range="'Sheet 1'"
        )

    @patch("sheets.services.sheets_manager.SheetsManager.invalidate_endpoint")
    def test_append_row_returns_constructed_row(self, _invalidate):
        service = MagicMock()
        values = service.spreadsheets.return_value.values.return_value
        values.append.return_value.execute.return_value = {
            "updates": {"updatedRange": "Sheet 1!A5:B5"}
        }
        with patch.object(SheetsManager, "_sheets_service", return_value=service):
            row = SheetsManager.append_row(
                self.endpoint, ["Name", "Age"], ["Ada", 36]
            )
        self.assertEqual(row, {"_id": 5, "Name": "Ada", "Age": "36"})

    @patch("sheets.services.sheets_manager.SheetsManager.invalidate_endpoint")
    @patch("sheets.services.sheets_manager.SheetsManager.read_private")
    def test_update_row_merges_and_stringifies(self, read_private, _invalidate):
        read_private.return_value = (
            ["Name", "Age"],
            [{"_id": 2, "Name": "Ada", "Age": "36"}],
        )
        service = MagicMock()
        service.spreadsheets.return_value.values.return_value.update.return_value.execute.return_value = {}
        with patch.object(SheetsManager, "_sheets_service", return_value=service):
            row = SheetsManager.update_row(self.endpoint, 2, {"Age": 37})
        self.assertEqual(row, {"_id": 2, "Name": "Ada", "Age": "37"})

    @patch("sheets.services.sheets_manager.SheetsManager.read_private")
    def test_delete_row_out_of_range(self, read_private):
        read_private.return_value = (["Name"], [{"_id": 2, "Name": "Ada"}])
        with self.assertRaises(SheetError) as ctx:
            SheetsManager.delete_row(self.endpoint, 99)
        self.assertEqual(ctx.exception.status_code, status.HTTP_404_NOT_FOUND)

    @patch("sheets.services.sheets_manager.SheetsManager.read_public_csv")
    def test_read_endpoint_cache_hit(self, read_public_csv):
        read_public_csv.return_value = (["Name"], [{"_id": 2, "Name": "Ada"}])
        SheetsManager.read_endpoint(self.endpoint)
        SheetsManager.read_endpoint(self.endpoint)
        read_public_csv.assert_called_once()

    def test_invalidate_endpoint_clears_cache(self):
        key = SheetsManager.cache_key(self.endpoint.pk)
        cache.set(key, {"headers": ["Name"], "rows": []})
        SheetsManager.invalidate_endpoint(self.endpoint)
        self.assertIsNone(cache.get(key))

    def test_write_lock_is_exclusive(self):
        self.assertTrue(SheetsManager.acquire_write_lock("abc"))
        self.assertFalse(SheetsManager.acquire_write_lock("abc"))
        SheetsManager.release_write_lock("abc")
        self.assertTrue(SheetsManager.acquire_write_lock("abc"))
        SheetsManager.release_write_lock("abc")

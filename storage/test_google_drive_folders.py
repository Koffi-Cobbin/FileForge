"""Tests for Google Drive file and folder operations."""
import io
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


class _FakeResponse:
    def __init__(
        self,
        payload=None,
        *,
        status_code=200,
        headers=None,
        chunks=None,
        content=None,
    ):
        self._payload = payload or {}
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = chunks or []
        if content is None:
            content = b"{}" if payload is not None else b""
        self.content = content
        self.text = content.decode("utf-8", "replace")

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size=None):
        yield from self._chunks

    def close(self):
        pass


class _FakeSession:
    def __init__(self, *, put_responses=None, request_responses=None):
        self._put_responses = list(put_responses or [])
        self._request_responses = list(request_responses or [])
        self.put_calls = []
        self.request_calls = []

    def put(self, url, **kwargs):
        self.put_calls.append((url, kwargs))
        return self._put_responses.pop(0)

    def request(self, method, url, **kwargs):
        self.request_calls.append((method, url, kwargs))
        return self._request_responses.pop(0)


class GoogleDriveFileOperationTests(TestCase):
    def setUp(self):
        self.provider = GoogleDriveProvider(
            credentials={
                "oauth2_client_id": "id",
                "oauth2_client_secret": "secret",
                "oauth2_refresh_token": "refresh",
                "folder_id": "root-folder",
            }
        )
        self.provider._session = _FakeSession()

    def test_upload_builds_parent_and_returns_result(self):
        metadata = {
            "id": "file-1",
            "name": "greeting.txt",
            "size": "5",
            "mimeType": "text/plain",
            "webViewLink": "https://drive.example/file-1",
        }

        with patch.object(
            self.provider,
            "_start_resumable_session",
            return_value="https://upload.example/session",
        ) as start, patch.object(
            self.provider,
            "_upload_file_to_session",
            return_value=metadata,
        ) as put:
            result = self.provider.upload(
                io.BytesIO(b"hello"),
                "greeting.txt",
                content_type="text/plain",
                folder="folder-id",
            )

        self.assertEqual(result.provider_file_id, "file-1")
        self.assertEqual(result.url, "https://drive.example/file-1")
        self.assertEqual(start.call_args.kwargs["metadata"]["parents"], ["folder-id"])
        self.assertEqual(start.call_args.kwargs["size"], 5)
        self.assertEqual(put.call_args.kwargs["size"], 5)

    def test_upload_sends_chunked_content_ranges(self):
        total = 5 * 1024 * 1024 + 1
        session = _FakeSession(
            put_responses=[
                _FakeResponse(status_code=308),
                _FakeResponse(payload={"id": "file-1"}, content=b'{"id": "file-1"}'),
            ]
        )
        self.provider._session = session

        result = self.provider._upload_file_to_session(
            "https://upload.example/session",
            io.BytesIO(b"a" * total),
            content_type="application/octet-stream",
            size=total,
        )

        self.assertEqual(result["id"], "file-1")
        self.assertEqual(len(session.put_calls), 2)
        first_range = session.put_calls[0][1]["headers"]["Content-Range"]
        second_range = session.put_calls[1][1]["headers"]["Content-Range"]
        self.assertEqual(first_range, f"bytes 0-{5 * 1024 * 1024 - 1}/{total}")
        self.assertEqual(
            second_range, f"bytes {5 * 1024 * 1024}-{total - 1}/{total}"
        )

    def test_zero_byte_upload_sends_empty_range(self):
        session = _FakeSession(
            put_responses=[
                _FakeResponse(payload={"id": "empty"}, content=b'{"id": "empty"}')
            ]
        )
        self.provider._session = session

        result = self.provider._upload_file_to_session(
            "https://upload.example/session",
            io.BytesIO(b""),
            content_type="text/plain",
            size=0,
        )

        self.assertEqual(result["id"], "empty")
        self.assertEqual(
            session.put_calls[0][1]["headers"]["Content-Range"], "bytes */0"
        )

    def test_stream_honours_range_response(self):
        metadata = _response({"size": 10, "mimeType": "text/plain"})
        stream_response = _FakeResponse(
            status_code=206, chunks=[b"234567"], content=b""
        )

        with patch.object(
            self.provider, "_drive_request", side_effect=[metadata, stream_response]
        ) as req:
            content = b"".join(self.provider.stream("file-1", start=2, end=7))

        self.assertEqual(content, b"234567")
        self.assertEqual(req.call_args_list[-1].kwargs["headers"], {"Range": "bytes=2-7"})

    def test_stream_slices_when_server_ignores_range(self):
        metadata = _response({"size": 10, "mimeType": "text/plain"})
        stream_response = _FakeResponse(
            status_code=200, chunks=[b"0123456789"], content=b""
        )

        with patch.object(
            self.provider, "_drive_request", side_effect=[metadata, stream_response]
        ):
            content = b"".join(self.provider.stream("file-1", start=2, end=7))

        self.assertEqual(content, b"234567")

    def test_delete_file_uses_requests_delete(self):
        with patch.object(
            self.provider, "_drive_request", return_value=_response({})
        ) as req:
            self.provider.delete("file-1")

        args, kwargs = req.call_args
        self.assertEqual(args, ("DELETE", "/files/file-1"))
        self.assertEqual(kwargs["params"], {"supportsAllDrives": "true"})

    def test_update_metadata_only_uses_patch(self):
        with patch.object(
            self.provider,
            "_drive_request",
            return_value=_response({"id": "file-1", "name": "new"}),
        ) as req:
            result = self.provider.update("file-1", name="new")

        args, kwargs = req.call_args
        self.assertEqual(args, ("PATCH", "/files/file-1"))
        self.assertEqual(kwargs["json"], {"name": "new"})
        self.assertEqual(result["name"], "new")

    def test_update_with_content_uses_resumable_session(self):
        with patch.object(
            self.provider,
            "_start_resumable_session",
            return_value="https://upload.example/session",
        ) as start, patch.object(
            self.provider,
            "_upload_file_to_session",
            return_value={"id": "file-1", "name": "new"},
        ):
            result = self.provider.update(
                "file-1",
                name="new",
                file=io.BytesIO(b"abc"),
                content_type="text/plain",
            )

        self.assertEqual(result["id"], "file-1")
        self.assertEqual(start.call_args.kwargs["file_id"], "file-1")
        self.assertEqual(start.call_args.kwargs["metadata"], {"name": "new"})

    def test_get_url_returns_web_view_link(self):
        with patch.object(
            self.provider,
            "_drive_request",
            return_value=_response({"webViewLink": "https://drive.example/file-1"}),
        ):
            url = self.provider.get_url("file-1")

        self.assertEqual(url, "https://drive.example/file-1")

    def test_generate_upload_url_returns_resumable_ticket(self):
        with patch.object(
            self.provider,
            "_start_resumable_session",
            return_value="https://upload.example/session",
        ) as start:
            ticket = self.provider.generate_upload_url(
                "greeting.txt",
                content_type="text/plain",
                size=5,
            )

        self.assertEqual(ticket.upload_url, "https://upload.example/session")
        self.assertEqual(ticket.method, "PUT")
        self.assertEqual(ticket.headers["Content-Type"], "text/plain")
        self.assertEqual(
            start.call_args.kwargs["metadata"],
            {"name": "greeting.txt", "parents": ["root-folder"]},
        )
        self.assertEqual(start.call_args.kwargs["size"], 5)

    def test_finalize_direct_upload_fetches_metadata(self):
        with patch.object(
            self.provider,
            "_drive_request",
            return_value=_response(
                {
                    "id": "file-1",
                    "name": "greeting.txt",
                    "size": "5",
                    "mimeType": "text/plain",
                    "webViewLink": "https://drive.example/file-1",
                }
            ),
        ):
            result = self.provider.finalize_direct_upload(
                {"provider_file_id": "file-1"}
            )

        self.assertEqual(result.provider_file_id, "file-1")
        self.assertEqual(result.metadata["name"], "greeting.txt")


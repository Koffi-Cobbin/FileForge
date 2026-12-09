# FileForge

> A pluggable cloud-storage bridge built with Django REST Framework. External apps authenticate with cryptographic API keys and route file uploads to any registered provider (Google Drive, Cloudinary, or a custom adapter) via a unified REST API. A built-in Google Sheets module also exposes managed spreadsheet tabs with per-method permissions.

---

## Stack

- **Python 3.12+** (tested on 3.13)
- **Django 5.1** (`Django>=5.0,<5.2`) with **Django REST Framework**
- **Django-Q2** for background tasks — uses the ORM as its broker, so no Redis is required
- **SQLite** for development; swap the `DATABASES` setting for Postgres in production
- **Gunicorn** for the production WSGI server

---

## Key Features

| Feature | Description |
|---|---|
| **Two-surface auth** | JWT for developer management (Apps, API keys); API keys (`ffk_...`) for server-to-server storage calls |
| **Pluggable providers** | Google Drive and Cloudinary built-in; add any backend by subclassing `BaseStorageProvider` |
| **Per-app credentials** | No environment fallbacks — each App registers a complete credential set, validated before every provider call |
| **Google Sheets API** | Expose public or private sheet tabs through managed endpoints with per-method permissions and optional anonymous reads |
| **Async & sync uploads** | Queue small files for background upload (Django-Q2) or block and get the result in one round-trip |
| **Direct upload** | FileForge returns a signed upload target (URL or form fields) so large files go straight from the client to the provider — never touching your server |
| **Range-aware streaming** | `GET /api/files/{id}/stream/` proxies files in 5 MB chunks and honours `Range` headers for audio/video seeking |
| **Folder support** | Organise files into hierarchical folders (Cloudinary and Google Drive) |
| **Collection support** | Group related assets into collections (Cloudinary) |
| **Secret masking** | Credential API responses mask sensitive fields; PATCH uses a `"***"` sentinel so partial updates never wipe stored secrets |
| **No Redis needed** | Django-Q2 uses the ORM as its broker — works out of the box with SQLite or Postgres |

---

## Quick Start

```bash
# 1. Clone and install dependencies
git clone https://github.com/your-org/fileforge.git
cd fileforge
pip install -r requirements.txt

# 2. Run migrations and create the database-backed cache table
#    (run.sh repeats these steps automatically)
python manage.py migrate
python manage.py createcachetable

# 3. Start the service in one terminal (migrates, creates the cache table,
#    starts the Q2 worker, and runs the dev server on :5000)
./run.sh

# 4. In another terminal, verify
curl http://localhost:5000/api/health/
```

```json
{ "status": "ok", "providers": ["cloudinary", "google_drive"] }
```

`run.sh` performs the `migrate` and `createcachetable` steps itself, starts a Django-Q2 worker in the background, and launches `runserver` on `0.0.0.0:5000`.

### First integration (5 steps)

```bash
# 1. Register a developer account
curl -X POST http://localhost:5000/auth/register/ \
  -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"StrongPass1!","password_confirm":"StrongPass1!"}'

# 2. Get a JWT token
TOKEN=$(curl -s -X POST http://localhost:5000/auth/token/ \
  -H "Content-Type: application/json" \
  -d '{"email":"you@example.com","password":"StrongPass1!"}' | python -c "import sys,json; print(json.load(sys.stdin)['access'])")

# 3. Create an App and get its ID
APP_ID=$(curl -s -X POST http://localhost:5000/auth/apps/ \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"My App"}' | python -c "import sys,json; print(json.load(sys.stdin)['id'])")

# 4. Create an API key — raw_key is shown only once, so capture it now
RAW_KEY=$(curl -s -X POST http://localhost:5000/auth/apps/$APP_ID/keys/ \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name":"production"}' | python -c "import sys,json; print(json.load(sys.stdin)['raw_key'])")

# 5. Register that App's provider credentials (required — there is no environment fallback)
curl -X POST http://localhost:5000/api/credentials/ \
  -H "Authorization: Bearer $RAW_KEY" \
  -H "Content-Type: application/json" \
  -d '{"provider":"cloudinary","credentials":{"cloud_name":"my-cloud","api_key":"123","api_secret":"secret"}}'
```

Use `RAW_KEY` (`ffk_...`) as `Authorization: Bearer <raw_key>` on all `/api/` storage calls. Provider-backed operations (upload, direct upload, rename, delete, stream, folders, collections) return `400` until a complete credential set exists for the App and provider.

---

## Project Structure

```
fileforge/
├── fileforge/                  # Django project (settings, URLs, renderers, WSGI/ASGI)
│   ├── settings.py
│   ├── urls.py
│   ├── renderers.py            # Read-only browsable API renderer
│   ├── wsgi.py
│   └── asgi.py
├── fileforge_auth/             # Management / control-plane app
│   ├── models.py               # DeveloperUser, App, ApiKey
│   ├── authentication.py       # ApiKeyAuthentication backend
│   ├── permissions.py          # IsAuthenticatedApp, IsAuthenticatedDeveloper
│   ├── serializers.py          # Registration, profile, app, key serializers
│   ├── token_serializers.py    # JWT token response serializer
│   ├── views.py                # Register, me, apps, keys
│   └── urls.py                 # Mounted at /auth/ (imports provider-credential views)
├── storage/                    # Storage / data-plane app
│   ├── models.py               # File, StorageCredential
│   ├── providers/
│   │   ├── base.py             # BaseStorageProvider contract
│   │   ├── registry.py         # Name → class mapping (plugin-ready)
│   │   ├── google_drive.py     # Google Drive adapter
│   │   └── cloudinary_provider.py
│   ├── services/
│   │   └── storage_manager.py  # Single orchestration entry point
│   ├── tasks/
│   │   └── file_tasks.py       # process_file_upload, cleanup_temp_files
│   ├── management/commands/
│   │   └── cleanup_temp.py     # Periodic temp-file cleanup command
│   ├── utils/                  # Temp storage, upload-strategy helper
│   ├── serializers.py
│   ├── views.py                # DRF views mounted at /api/
│   └── urls.py
├── sheets/                     # Google Sheets app
│   ├── models.py               # SheetEndpoint
│   ├── serializers.py
│   ├── services/
│   │   └── sheets_manager.py   # Google Sheets read/write orchestration
│   ├── throttles.py
│   ├── views.py                # Management + data API views
│   ├── urls.py                 # Data API mounted at /api/sheets/
│   └── management_urls.py      # Management API under /auth/apps/{id}/sheets/
├── templates/
│   └── rest_framework/
│       └── read_only_api.html  # Browser renderer without write forms
├── docs/
│   └── DOCUMENTATION.md        # Full API reference and architecture
├── manage.py
├── run.sh                      # Dev launcher: migrate → createcachetable → qcluster → runserver
└── requirements.txt
```

---

## Authentication

FileForge exposes two independent API surfaces:

| Surface | Base path | Auth method | Used by |
|---|---|---|---|
| Management API | `/auth/` | JWT (`Authorization: Bearer <access_token>`) | Developers — creating Apps, issuing API keys |
| Storage API | `/api/` | API Key (`Authorization: Bearer ffk_...`) | Your backend servers — uploading and managing files |

> **Important:** Never expose API keys to browsers or end users. All `/api/` calls should be made server-side.

### Getting a JWT token (management)

```http
POST /auth/token/ HTTP/1.1
Content-Type: application/json

{"email": "you@example.com", "password": "..."}
```

### Using an API key (storage)

```http
GET /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

---

## Architecture

| Layer | Path | Notes |
|---|---|---|
| Auth models | `fileforge_auth/models.py` | `DeveloperUser`, `App`, `ApiKey` — identity and ownership |
| Auth backend | `fileforge_auth/authentication.py` | Validates `Bearer ffk_...` tokens |
| Permissions | `fileforge_auth/permissions.py` | `IsAuthenticatedApp` (API key), `IsAuthenticatedDeveloper` (JWT + `DeveloperUser` instance check) |
| Auth views | `fileforge_auth/views.py` | Register, token, me, app CRUD, key management |
| Renderers | `fileforge/renderers.py` | Read-only browsable API renderer (browser UI without write forms) |
| Provider interface | `storage/providers/base.py` | `BaseStorageProvider` — strict contract all providers must satisfy |
| Provider registry | `storage/providers/registry.py` | Name → class mapping; plugin-ready |
| Built-in providers | `storage/providers/` | Google Drive (OAuth2 + service account) and Cloudinary; credentials validated per App |
| Service layer | `storage/services/storage_manager.py` | Single entry point for storage operations; resolves and validates per-App credentials before routing to a provider |
| Async tasks | `storage/tasks/file_tasks.py` | `process_file_upload`, `cleanup_temp_files` |
| Utilities | `storage/utils/` | Disk temp storage; upload-strategy threshold helper |
| Storage models | `storage/models.py` | `File`, `StorageCredential` |
| Storage API | `storage/views.py`, `storage/urls.py` | DRF views mounted at `/api/` — mostly API key auth; `/api/health/` and `/api/providers/` are public; also hosts the JWT provider-credential views mounted under `/auth/apps/{id}/providers/` |
| Sheets models | `sheets/models.py` | `SheetEndpoint` — per-App sheet configuration |
| Sheets service | `sheets/services/sheets_manager.py` | Google Sheets read/write orchestration and service-account auth |
| Sheets API | `sheets/views.py`, `sheets/urls.py`, `sheets/management_urls.py` | Management endpoints under `/auth/apps/{id}/sheets/`; data endpoints under `/api/sheets/` |

---

## Endpoint Overview

### Management API (`/auth/`) — JWT required

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/auth/register/` | Create developer account (public) |
| `POST` | `/auth/token/` | Obtain JWT pair (public) |
| `POST` | `/auth/token/refresh/` | Refresh JWT pair (public) |
| `GET/PATCH` | `/auth/me/` | Developer profile |
| `POST` | `/auth/me/change-password/` | Change password |
| `GET/POST` | `/auth/apps/` | List / create Apps |
| `GET/PATCH/DELETE` | `/auth/apps/{id}/` | App detail |
| `GET/POST` | `/auth/apps/{id}/keys/` | List / create API keys |
| `POST` | `/auth/apps/{id}/keys/{key_id}/revoke/` | Revoke an API key |
| `GET/POST` | `/auth/apps/{id}/providers/` | List / upsert provider credentials via JWT |
| `GET/PATCH/DELETE` | `/auth/apps/{id}/providers/{provider}/` | Provider credential detail |
| `GET/POST` | `/auth/apps/{id}/sheets/` | List / create Google Sheets endpoints |
| `GET/PATCH/DELETE` | `/auth/apps/{id}/sheets/{id}/` | Sheet endpoint detail and method configuration |
| `GET` | `/auth/apps/{id}/sheets/service-account/` | Get the service-account email |

### Storage API (`/api/`) — API key required (except public discovery)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health/` | Liveness probe (public) |
| `GET` | `/api/providers/` | Registered providers and capabilities (public) |
| `GET/POST` | `/api/credentials/` | List / upsert per-app credentials |
| `GET/PATCH/DELETE` | `/api/credentials/{id}/` | Credential detail |
| `GET/POST` | `/api/files/` | List files / upload (async or sync mode) |
| `GET/PATCH/DELETE` | `/api/files/{id}/` | File detail, rename, delete |
| `GET` | `/api/files/{id}/stream/` | Stream file bytes (Range-aware) |
| `POST` | `/api/files/direct-upload/` | Initiate direct upload (returns signed URL) |
| `POST` | `/api/files/direct-upload/complete/` | Finalize direct upload |
| `GET/POST` | `/api/sheets/{slug}/` | Read or append sheet rows |
| `GET/PUT/DELETE` | `/api/sheets/{slug}/{row_id}/` | Read, update, or delete one row |
| `GET/POST` | `/api/folders/` | List / create folders |
| `DELETE` | `/api/folders/{path}/` | Delete a folder |
| `GET/POST` | `/api/collections/` | List / create collections |
| `GET` | `/api/collections/{id}/` | Collection details |
| `POST/DELETE` | `/api/collections/{id}/assets/` | Add / remove assets from collection |

---

## Sample Requests & Responses

#### `GET /` — Service description

```http
GET / HTTP/1.1
Host: localhost:5000
```

```json
{
  "service": "FileForge",
  "description": "Pluggable cloud storage bridge",
  "endpoints": {
    "register": "/auth/register/",
    "token_obtain": "/auth/token/",
    "token_refresh": "/auth/token/refresh/",
    "me": "/auth/me/",
    "change_password": "/auth/me/change-password/",
    "apps": "/auth/apps/",
    "app_detail": "/auth/apps/{id}/",
    "app_keys": "/auth/apps/{id}/keys/",
    "app_key_revoke": "/auth/apps/{id}/keys/{key_id}/revoke/",
    "files_list_create": "/api/files/",
    "file_detail": "/api/files/{id}/",
    "direct_upload_init": "/api/files/direct-upload/",
    "direct_upload_complete": "/api/files/direct-upload/complete/",
    "providers": "/api/providers/",
    "credentials": "/api/credentials/",
    "health": "/api/health/",
    "sheets": "/api/sheets/{slug}/",
    "sheet_management": "/auth/apps/{id}/sheets/"
  }
}
```

---

#### `GET /api/health/` — Liveness probe

```http
GET /api/health/ HTTP/1.1
Host: localhost:5000
```

```json
{ "status": "ok", "providers": ["cloudinary", "google_drive"] }
```

---

#### `GET /api/providers/` — List providers and capabilities

Public — no authentication required.

```http
GET /api/providers/ HTTP/1.1
```

```json
{
  "providers": [
    { "name": "cloudinary", "supports_direct_upload": true, "supports_streaming": false, "supports_folders": true, "supports_collections": true },
    { "name": "google_drive", "supports_direct_upload": true, "supports_streaming": true, "supports_folders": true, "supports_collections": false }
  ]
}
```

---

#### `GET /api/credentials/` — List credentials

```http
GET /api/credentials/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```json
[
  {
    "id": 1,
    "owner": "app_xk3m9pq7rz1c",
    "provider": "cloudinary",
    "credentials": {
      "cloud_name": "my-cloud",
      "api_key": "***",
      "api_secret": "***"
    },
    "is_default": true,
    "created_at": "2026-04-01T10:00:00Z",
    "updated_at": "2026-04-01T10:00:00Z"
  }
]
```

---

#### `POST /api/credentials/` — Create or update credentials

```http
POST /api/credentials/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "provider": "cloudinary",
  "credentials": {
    "cloud_name": "my-cloud",
    "api_key": "123456789012345",
    "api_secret": "my-api-secret"
  },
  "is_default": true
}
```

```json
HTTP/1.1 201 Created

{
  "id": 1,
  "owner": "app_xk3m9pq7rz1c",
  "provider": "cloudinary",
  "credentials": {
    "cloud_name": "my-cloud",
    "api_key": "***",
    "api_secret": "***"
  },
  "is_default": true,
  "created_at": "2026-04-01T10:00:00Z",
  "updated_at": "2026-04-01T10:00:00Z"
}
```

> Sensitive credential fields (including `api_key`, `api_secret`, OAuth secrets, and service-account values) are masked as `"***"` in all responses. Send `"***"` for any field you want to leave unchanged on update. `is_default` is informational only — it never enables cross-App or environment fallback.

---

#### `POST /api/files/` — Upload a file

Files at or below the provider's sync threshold (5 MB by default, 10 MB for Cloudinary) can use `mode: "async"` (default — returns 202 immediately, poll for result) or `mode: "sync"` (blocks until the upload completes, returns 200). Larger files must use the direct-upload flow.

**Basic upload:**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----Boundary

------Boundary
Content-Disposition: form-data; name="file"; filename="report.pdf"
Content-Type: application/pdf

<binary file data>
------Boundary
Content-Disposition: form-data; name="provider"

cloudinary
------Boundary--
```

**Upload to a specific folder:**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----Boundary

------Boundary
Content-Disposition: form-data; name="file"; filename="shoe-photo.jpg"
Content-Type: image/jpeg

<binary file data>
------Boundary
Content-Disposition: form-data; name="provider"

cloudinary
------Boundary
Content-Disposition: form-data; name="folder"

products/shoes
------Boundary--
```

**Upload and add to a collection:**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----Boundary

------Boundary
Content-Disposition: form-data; name="file"; filename="banner.png"
Content-Type: image/png

<binary file data>
------Boundary
Content-Disposition: form-data; name="provider"

cloudinary
------Boundary
Content-Disposition: form-data; name="collection_id"

12345
------Boundary--
```

```json
HTTP/1.1 202 Accepted

{
  "id": 43,
  "name": "report.pdf",
  "size": 512000,
  "content_type": "application/pdf",
  "provider": "cloudinary",
  "provider_file_id": null,
  "url": null,
  "status": "pending",
  "owner": "app_xk3m9pq7rz1c",
  "upload_strategy": "async",
  "folder": "products/shoes",
  "collection_id": "12345",
  "collection_name": "",
  "created_at": "2026-04-27T09:00:00Z",
  "updated_at": "2026-04-27T09:00:00Z"
}
```

Poll `GET /api/files/43/` until `status` is `"completed"` or `"failed"`.

**Errors:**

```json
HTTP/1.1 413  { "detail": "File exceeds maximum upload size of 104857600 bytes." }
HTTP/1.1 413  { "detail": "File is too large for sync upload on this provider; use POST /api/files/direct-upload/ instead.", "provider": "cloudinary", "size": 12582912 }
```

---

#### `GET /api/files/{id}/` — Retrieve a file

```http
GET /api/files/43/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```json
{
  "id": 43,
  "name": "report.pdf",
  "size": 512000,
  "status": "completed",
  "provider": "cloudinary",
  "provider_file_id": "report",
  "url": "https://res.cloudinary.com/my-cloud/raw/upload/report.pdf",
  "owner": "app_xk3m9pq7rz1c",
  "upload_strategy": "async",
  "created_at": "2026-04-27T09:00:00Z",
  "updated_at": "2026-04-27T09:00:06Z"
}
```

---

#### `PATCH /api/files/{id}/` — Rename a file

```http
PATCH /api/files/43/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{ "name": "q1-report-final.pdf" }
```

---

#### `DELETE /api/files/{id}/` — Delete a file

Removes the record and deletes the underlying object from the provider.

```http
DELETE /api/files/43/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```
HTTP/1.1 204 No Content
```

---

#### `GET /api/files/{id}/stream/` — Stream a file (Range-aware)

```http
GET /api/files/43/stream/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Range: bytes=0-1048575
```

```
HTTP/1.1 206 Partial Content
Content-Type: audio/mpeg
Content-Range: bytes 0-1048575/8388608
Accept-Ranges: bytes
```

Only providers with `supports_streaming: true` (e.g. Google Drive) use native chunked streaming. Others load the full file via `download()`.

---

#### `POST /api/files/direct-upload/` — Initiate a direct upload

Use for files above the provider's sync threshold. The file bytes never pass through FileForge.

**Basic direct upload:**

```http
POST /api/files/direct-upload/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{ "name": "large-video.mp4", "provider": "cloudinary", "size": 52428800, "content_type": "video/mp4" }
```

**Direct upload to a specific folder:**

```http
POST /api/files/direct-upload/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "name": "product-demo.mp4",
  "provider": "cloudinary",
  "size": 104857600,
  "content_type": "video/mp4",
  "folder": "products/videos"
}
```

```json
HTTP/1.1 201 Created

{
  "file_id": 44,
  "upload_url": "https://api.cloudinary.com/v1_1/my-cloud/video/upload",
  "method": "POST",
  "fields": { "timestamp": "...", "public_id": "large-video", "api_key": "...", "signature": "..." },
  "headers": {},
  "expires_in": null,
  "provider_ref": { "public_id": "large-video", "resource_type": "video" }
}
```

Upload directly to `upload_url` using the returned `method` and `fields`, then call `/complete/`.

---

#### `POST /api/files/direct-upload/complete/` — Finalize a direct upload

```http
POST /api/files/direct-upload/complete/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "file_id": 44,
  "provider_file_id": "large-video",
  "url": "https://res.cloudinary.com/my-cloud/video/upload/large-video.mp4",
  "provider_response": { "public_id": "large-video", "resource_type": "video", "bytes": 52428800 }
}
```

```json
HTTP/1.1 200 OK

{ "id": 44, "status": "completed", "url": "https://res.cloudinary.com/my-cloud/video/upload/large-video.mp4", ... }
```

---

#### `GET /api/folders/` — List folders

```http
GET /api/folders/?provider=cloudinary HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```json
HTTP/1.1 200 OK

{
  "folders": [
    { "name": "products", "path": "products", "created_at": "2026-04-01T10:00:00Z" },
    { "name": "avatars", "path": "avatars", "created_at": "2026-04-01T10:00:00Z" }
  ]
}
```

---

#### `POST /api/folders/` — Create a folder

```http
POST /api/folders/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "provider": "cloudinary",
  "path": "products/shoes"
}
```

```json
HTTP/1.1 201 Created

{
  "name": "shoes",
  "path": "products/shoes",
  "created_at": "2026-04-27T09:00:00Z"
}
```

---

#### `DELETE /api/folders/{path}/` — Delete a folder

```http
DELETE /api/folders/products/shoes/?provider=cloudinary HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```
HTTP/1.1 204 No Content
```

> Note: Cloudinary only allows deleting empty folders.

---

#### `GET /api/collections/` — List collections

```http
GET /api/collections/?provider=cloudinary HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

```json
HTTP/1.1 200 OK

{
  "collections": [
    {
      "id": "12345",
      "name": "product-photos",
      "description": "High-quality product images",
      "asset_count": 42,
      "created_at": "2026-04-01T10:00:00Z"
    }
  ]
}
```

---

#### `POST /api/collections/` — Create a collection

```http
POST /api/collections/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "provider": "cloudinary",
  "name": "marketing-assets",
  "description": "Assets for marketing campaigns"
}
```

```json
HTTP/1.1 201 Created

{
  "id": "12346",
  "name": "marketing-assets",
  "description": "Assets for marketing campaigns",
  "asset_count": 0,
  "created_at": "2026-04-27T09:00:00Z"
}
```

---

#### `POST /api/collections/{id}/assets/` — Add files to collection

```http
POST /api/collections/12345/assets/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "provider": "cloudinary",
  "file_ids": ["products/shoe-photo", "products/shoe-angle"]
}
```

```json
HTTP/1.1 200 OK

{
  "id": "12345",
  "name": "product-photos",
  "asset_count": 44
}
```

---

## Google Sheets API

Register a public or private Google tab through the JWT management API:

```http
POST /auth/apps/{app_id}/sheets/ HTTP/1.1
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "name": "Team Sheet",
  "sheet_url": "https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit",
  "tab_name": "People",
  "is_public_sheet": false,
  "allow_get": true,
  "allow_post": false,
  "allow_put": false,
  "allow_delete": false,
  "read_requires_key": false
}
```

The data API is available at `/api/sheets/{slug}/`. Public sheets can read
anonymously when `read_requires_key=false`; keyed reads and all writes require
the owning App's `ffk_` key and the corresponding method flag.

Private sheets and every write use the configured Google service account.
Share private sheets with the email returned by
`GET /auth/apps/{app_id}/sheets/service-account/` and grant Editor access for
writes.

### Data API

```http
GET /api/sheets/{slug}/?limit=50&offset=0&Name=Ada
Authorization: Bearer ffk_...        # only when read_requires_key=true
```

- `limit` defaults to `100` and is capped by `SHEETS_MAX_LIMIT` (default `1000`).
- `offset` defaults to `0`.
- Any other query parameter filters rows by case-insensitive exact match on that
  column. An unknown column returns `400` with the valid column names.
- `GET /api/sheets/{slug}/{row_id}/` returns one row or `404`.
- `POST` appends a row, `PUT` performs a partial update, and `DELETE` removes a
  row. Writes require the owning App's `ffk_` key and the matching `allow_*`
  flag.
- The header row is row 1 and cannot be modified or deleted through the API.

Error responses use DRF's standard shape (`{"detail": "..."}`). Status codes:
`400` invalid input, `401` missing/invalid key, `403` another App's key,
`404` endpoint/row missing, `405` method disabled, `409` write-lock timeout,
`413` body or sheet too large, `429` throttled, `502` Google unreachable or
permission error, `503` Google quota exhausted, `504` Google timeout.

Rows are returned as JSON objects keyed by header names, plus `_id`, which is
the sheet row number starting at 2. All values are strings. API-supplied values
use Google Sheets `RAW` input, so values beginning with `=` are not executed as
formulas.

### Known limitations

- `_id` is the sheet row number and shifts after a delete, so previously
  returned ids may point at different rows.
- All values are strings; there is no type inference.
- Public sheet reads depend on Google's CSV export and may be rate-limited by
  Google.
- Anonymous reads expose the sheet to anyone with the endpoint URL. Slugs are
  not secret.
- Writes require the service account to have Editor access. Heavy write traffic
  is bounded by Google's Sheets API quotas.

---

## Adding a Custom Provider

1. Create `storage/providers/<name>.py` subclassing `BaseStorageProvider`:

```python
from .base import BaseStorageProvider, ProviderConfigurationError, UploadResult

class MyProvider(BaseStorageProvider):
    name = "my_provider"
    supports_direct_upload = False
    supports_streaming = False
    supports_folders = False
    supports_collections = False

    def validate_credentials(self):
        # Called by StorageManager before every operation. Reject a missing
        # or incomplete per-App credential set; never rely on env defaults.
        if not self.credentials.get("api_token"):
            raise ProviderConfigurationError(
                "MyProvider requires an `api_token` credential for this app."
            )

    def upload(self, file, path, *, content_type=None, size=None, folder=None, **kwargs):
        return UploadResult(provider_file_id="...", url="...")

    def download(self, file_id, **kwargs): ...
    def delete(self, file_id, **kwargs): ...
    def update(self, file_id, **kwargs): ...
    def get_url(self, file_id, **kwargs): ...
    
    # Optional: Override these if your provider supports folders
    # def list_folders(self, path="", **kwargs): ...
    # def create_folder(self, path, **kwargs): ...
    # def delete_folder(self, path, **kwargs): ...
    
    # Optional: Override these if your provider supports collections
    # def list_collections(self, **kwargs): ...
    # def create_collection(self, name, **kwargs): ...
    # def add_to_collection(self, collection_id, file_ids, **kwargs): ...
    # def remove_from_collection(self, collection_id, file_ids, **kwargs): ...
```

2. Register it in `storage/providers/registry.py` inside `register_default_providers()`.

3. Store credentials per App via `POST /api/credentials/` (or the JWT-authenticated `/auth/apps/{id}/providers/` endpoint). There are no environment-level fallbacks; `StorageManager` validates the App's credential set before every provider call.

No views, serializers, or services need to change.

---

## Configuration

| Variable | Default | Description |
|---|---|---|
| `SECRET_KEY` | *(insecure dev key)* | Django secret key. **Required in production** — server refuses to start with `RuntimeError` if `DJANGO_DEBUG=0` and this is not set. |
| `DJANGO_DEBUG` | `1` | Set to `0` in production. |
| `FILEFORGE_MAX_UPLOAD_SIZE` | `104857600` (100 MB) | Hard limit on accepted file size. |
| `FILEFORGE_DEFAULT_MAX_SYNC_SIZE` | `5242880` (5 MB) | Files larger than this are redirected to the direct-upload flow. |
| `FILEFORGE_GOOGLE_DRIVE_MAX_SYNC_SIZE` | `5242880` (5 MB) | Per-provider sync threshold override. |
| `FILEFORGE_CLOUDINARY_MAX_SYNC_SIZE` | `10485760` (10 MB) | Per-provider sync threshold override. |
| `FILEFORGE_TEMP_DIR` | `{BASE_DIR}/tmp_uploads` | Buffer directory for incoming files. Created on first startup. |
| `FILEFORGE_Q_WORKERS` | `2` | Django-Q2 background worker threads. |
| `FILEFORGE_Q_SYNC` | `0` | Set to `1` to run background tasks synchronously (useful in tests). |
| `JWT_ACCESS_MINUTES` | `30` | JWT access token lifetime. |
| `JWT_REFRESH_DAYS` | `7` | JWT refresh token lifetime (rotation enabled). |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | *(unset)* | Google service-account key JSON. **Sheets module only** — not a storage fallback. |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | *(unset)* | Path to the Google service-account key JSON. **Sheets module only** — not a storage fallback. |
| `SHEETS_CACHE_TTL` | `30` | Google Sheets row cache lifetime in seconds. |
| `SHEETS_ANON_RATE` | `120/min` | Anonymous Sheets GET throttle. |
| `SHEETS_KEY_RATE` | `600/min` | Keyed Sheets request throttle. |
| `SHEETS_WRITE_RATE` | `30/min` | Per-endpoint write throttle. |
| `SHEETS_MAX_LIMIT` | `1000` | Maximum rows returned per page. |
| `SHEETS_HTTP_TIMEOUT` | `10` | Public Google Sheets CSV HTTP timeout. |

**Google Drive** — credentials are stored per app via `POST /api/credentials/` (pick one complete mode):

| Credential fields | Mode |
|---|---|
| `oauth2_client_id` + `oauth2_client_secret` + `oauth2_refresh_token` | OAuth2 (personal Drive) |
| `service_account_json` or `service_account_file` | Service account (Workspace / shared drives) |
| `folder_id` | Both — optional parent folder |

**Cloudinary** — credentials are stored per app, not in environment variables:

```json
{ "provider": "cloudinary", "credentials": { "url": "cloudinary://api_key:api_secret@cloud_name" } }
```

or `cloud_name` + `api_key` + `api_secret`. Partial credential sets are rejected.

There are **no environment-level storage fallbacks**. Every App must register a complete credential set for each provider it uses; missing or incomplete credentials return `400`. The only Google environment variables read by the backend are `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_SERVICE_ACCOUNT_FILE`, which are used by the Sheets module.

### Google Drive provider notes

- **Chunked/resumable uploads** — 5 MB chunks over the Drive REST API using a `requests`-based authorized session (works through the PythonAnywhere free-tier proxy).
- **Range-aware streaming** — `GET /api/files/{id}/stream/` proxies the file in 5 MB chunks and honours `Range` headers, enabling seeking in audio/video players.
- **Folder helper** — `find_or_create_folder(name, parent_id)` builds Drive folder hierarchies on demand.
- **Capability advertisement** — `supports_streaming: true` is reported by `GET /api/providers/`.
- Partial credential sets are rejected: provide all three OAuth2 keys, or a service account, plus an optional `folder_id`.

---

## Production Deployment

A VM-style deployment is recommended so the Django-Q worker stays alive alongside the web server. Run migrations, create the database-backed cache table, start the Q cluster in the background, then serve the WSGI app with Gunicorn:

```bash
python manage.py migrate --noinput
python manage.py createcachetable
python manage.py qcluster &
exec gunicorn --bind 0.0.0.0:5000 --workers 2 fileforge.wsgi:application
```

**Required environment variables**

- `SECRET_KEY` — Django secret key (required; the server refuses to start with the insecure default when `DJANGO_DEBUG=0`).
- `GOOGLE_SERVICE_ACCOUNT_JSON` or `GOOGLE_SERVICE_ACCOUNT_FILE` — optional, Sheets module only.

Set `DJANGO_DEBUG=0` in production and update `ALLOWED_HOSTS` / `CSRF_TRUSTED_ORIGINS` in `fileforge/settings.py` for your domain — non-debug mode currently pins them to the PythonAnywhere hostnames.

Storage credentials are **not** environment variables. Each App must register a complete credential set via `POST /api/credentials/`:

- **Google Drive** — OAuth2 (`oauth2_client_id` + `oauth2_client_secret` + `oauth2_refresh_token`) or service account (`service_account_json` / `service_account_file`), plus optional `folder_id`.
- **Cloudinary** — `url`, or `cloud_name` + `api_key` + `api_secret`.

Optional tunables are listed in [Configuration](#configuration).

---

## Contributing

1. Fork the repository and create a feature branch.
2. Follow the existing code style — DRF views with explicit `authentication_classes` and `permission_classes` on every view.
3. Add or update tests in `fileforge_auth/tests.py`, `storage/tests.py`, or `sheets/tests.py`.
4. Open a pull request describing what changed and why.

See [docs/DOCUMENTATION.md](./docs/DOCUMENTATION.md) for the full API reference, provider guide, and architecture details.

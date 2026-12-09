# FileForge

**Developer Documentation** — *Pluggable Cloud Storage Bridge*

Version 2.1 · May 2026

---

## Table of Contents

- [1. Overview](#1-overview)
  - [1.1 Key Concepts](#11-key-concepts)
  - [1.2 Architecture Overview](#12-architecture-overview)
  - [1.3 Two-Surface API Design](#13-two-surface-api-design)
- [2. Getting Started](#2-getting-started)
  - [2.1 Requirements](#21-requirements)
  - [2.2 Installation](#22-installation)
  - [2.3 First Steps After Installation](#23-first-steps-after-installation)
  - [2.4 Production Deployment](#24-production-deployment)
- [3. Configuration](#3-configuration)
  - [3.1 Core Settings](#31-core-settings)
  - [3.2 JWT Settings](#32-jwt-settings)
  - [3.3 Google Credentials](#33-google-credentials)
  - [3.4 Cloudinary Credentials](#34-cloudinary-credentials)
  - [3.5 Per-Provider Sync Size Overrides](#35-per-provider-sync-size-overrides)
  - [3.6 Per-App Credentials (Required)](#36-per-app-credentials-required)
- [4. Authentication & Ownership](#4-authentication--ownership)
  - [4.1 Developer Accounts (JWT)](#41-developer-accounts-jwt)
  - [4.2 App API Keys (Storage API)](#42-app-api-keys-storage-api)
  - [4.3 Owner Scoping](#43-owner-scoping)
  - [4.4 Multi-Tenant Usage](#44-multi-tenant-usage)
  - [4.5 Permission Classes](#45-permission-classes)
- [5. Management API Reference (`/auth/`)](#5-management-api-reference-auth)
  - [5.1 Registration](#51-registration)
  - [5.2 Tokens](#52-tokens)
  - [5.3 Developer Profile](#53-developer-profile)
  - [5.4 Apps](#54-apps)
  - [5.5 API Keys](#55-api-keys)
- [6. Storage API Reference (`/api/`)](#6-storage-api-reference-api)
  - [6.1 Health Check](#61-health-check)
  - [6.2 Providers](#62-providers)
  - [6.3 Credentials](#63-credentials)
  - [6.4 Files — List & Upload](#64-files--list--upload)
  - [6.5 Files — Detail, Rename, Delete](#65-files--detail-rename-delete)
  - [6.6 Direct Upload](#66-direct-upload)
  - [6.7 File Streaming](#67-file-streaming)
- [7. Upload Flow Guide](#7-upload-flow-guide)
  - [7.1 Choosing the Right Flow](#71-choosing-the-right-flow)
  - [7.2 Async Upload — Full Flow](#72-async-upload--full-flow)
  - [7.3 Sync Upload — Full Flow](#73-sync-upload--full-flow)
  - [7.4 Direct Upload — Full Flow](#74-direct-upload--full-flow)
  - [7.5 File Status Reference](#75-file-status-reference)
- [8. Provider Guide](#8-provider-guide)
  - [8.1 Cloudinary](#81-cloudinary)
  - [8.2 Google Drive](#82-google-drive)
  - [8.3 Adding a Custom Provider](#83-adding-a-custom-provider)
  - [8.4 Google Sheets](#84-google-sheets)
- [9. Data Models](#9-data-models)
  - [9.1 `DeveloperUser`](#91-developeruser)
  - [9.2 App](#92-app)
  - [9.3 `ApiKey`](#93-apikey)
  - [9.4 File](#94-file)
  - [9.5 `StorageCredential`](#95-storagecredential)
- [10. Migrating from v1](#10-migrating-from-v1)
  - [10.1 What Changed](#101-what-changed)
  - [10.2 Upgrade Steps](#102-upgrade-steps)
  - [10.3 Owner Resolution](#103-owner-resolution)
- [11. Error Handling](#11-error-handling)
  - [11.1 HTTP Status Codes](#111-http-status-codes)
  - [11.2 Error Response Shape](#112-error-response-shape)
  - [11.3 Authentication Errors](#113-authentication-errors)
- [12. Background Tasks](#12-background-tasks)
  - [12.1 Django-Q2 Configuration](#121-django-q2-configuration)
  - [12.2 `process_file_upload`](#122-process_file_upload)
  - [12.3 `cleanup_temp_files`](#123-cleanup_temp_files)
  - [12.4 Synchronous Fallback](#124-synchronous-fallback)
- [13. Integration Examples](#13-integration-examples)
  - [13.1 Complete Onboarding — Python](#131-complete-onboarding--python)
  - [13.2 Complete Onboarding — JavaScript](#132-complete-onboarding--javascript)
  - [13.3 Direct Upload (Large File) — JavaScript](#133-direct-upload-large-file--javascript)
- [14. Security Considerations](#14-security-considerations)
  - [14.1 API Key Handling](#141-api-key-handling)
  - [14.2 Never Expose FileForge Directly](#142-never-expose-fileforge-directly)
  - [14.3 JWT Token Security](#143-jwt-token-security)
  - [14.4 Credential Storage](#144-credential-storage)
  - [14.5 Temp File Security](#145-temp-file-security)
  - [14.6 HTTPS & CSRF](#146-https--csrf)
- [15. Troubleshooting](#15-troubleshooting)
- [16. Testing](#16-testing)
  - [16.1 Running the Test Suite](#161-running-the-test-suite)
  - [16.2 Test Coverage](#162-test-coverage)
  - [16.3 Useful Test Settings](#163-useful-test-settings)

## 1. Overview

FileForge is a pluggable cloud-storage bridge built with Django and Django REST Framework. It lets external applications connect one or more cloud storage providers—Google Drive, Cloudinary, or any custom provider—and route file uploads through a unified REST API, without each calling application needing to know the specifics of any individual storage service.

FileForge is infrastructure: a self-hosted service that a developer deploys and then calls from their own backend. It handles credential management, async upload queuing, direct-upload orchestration, and file lifecycle tracking. Version 2.0 adds a full authentication and multi-tenancy layer: developer accounts, registered apps, and cryptographic API keys.

### 1.1 Key Concepts

| Concept | Description |
| --- | --- |
| Provider | A cloud storage backend (Google Drive, Cloudinary). Each provider is a stateless adapter implementing a standard interface. |
| `DeveloperUser` | A human who registers an account and owns one or more Apps. Authenticates via JWT. |
| App | A named integration registered by a `DeveloperUser`. Holds an `owner_slug` that scopes all files and credentials to that integration. Owner identity is derived exclusively from the authenticated API key — there is no header-based fallback. |
| `ApiKey` | A hashed secret (prefix `ffk_`) bound to an App. External servers include it as a Bearer token to authenticate storage API calls. |
| Owner slug | A stable random identifier (e.g. `app_xk3m9pq7rz1c`) generated when an App is created. Stored on every File and `StorageCredential` row so data is scoped correctly. |
| File record | A database row tracking a file's metadata, upload status, and reference to the provider's own file ID. |
| Async upload | Small files are buffered to disk then uploaded to the provider by a background worker (Django-Q2). The API returns immediately with status: pending. |
| Direct upload | Large files bypass FileForge entirely. FileForge issues a signed URL; the client uploads straight to the provider. |
| Credential | Provider-specific secrets stored per app owner. Required for every provider call; there is no environment-level fallback. |

### 1.2 Architecture Overview

| Layer | Path | Responsibility |
| --- | --- | --- |
| Auth models | `fileforge_auth/models.py` | `DeveloperUser`, App, `ApiKey` — the identity and ownership layer |
| Auth backend | `fileforge_auth/authentication.py` | `ApiKeyAuthentication` — validates Bearer `ffk_...` tokens |
| Permissions | `fileforge_auth/permissions.py` | `IsAuthenticatedApp` (API key), `IsAuthenticatedDeveloper` (JWT) |
| Auth views | `fileforge_auth/views.py` | Register, login, me, app CRUD, key management |
| Provider interface | `storage/providers/base.py` | `BaseStorageProvider` — strict contract all providers must satisfy |
| Provider registry | `storage/providers/registry.py` | Name → class mapping; plugin-ready |
| Built-in providers | `storage/providers/` | Google Drive and Cloudinary adapters |
| Service layer | `storage/services/storage_manager.py` | Single orchestration entry point; resolves credentials and routes calls |
| Async tasks | `storage/tasks/file_tasks.py` | `process_file_upload`, `cleanup_temp_files` |
| Utilities | `storage/utils/` | Disk temp storage; upload strategy threshold helper |
| Storage models | `storage/models.py` | File and `StorageCredential` |
| Storage API | `storage/views.py` + `urls.py` | DRF views mounted at `/api/` — require API key auth |

> **Design principle**
>
> Views and tasks never import provider classes directly — all provider access goes through `StorageManager`. The management (auth) API and the storage API are two independent surfaces with two independent authentication schemes: JWT for humans, API keys for machines.

### 1.3 Two-Surface API Design

FileForge exposes two distinct API surfaces that must never be mixed:

| Surface | Base path | Authentication | Actors |
| --- | --- | --- | --- |
| Management API | `/auth/` | JWT (Bearer access token) | Developer (human, browser or tooling) |
| Storage API | `/api/` | API Key (Bearer `ffk_...`) | External app (server-to-server) |

## 2. Getting Started

### 2.1 Requirements

- Python 3.11 or 3.12
- No Redis or external broker required — Django-Q2 uses the SQLite ORM broker in development
- Internet access from the server to the chosen cloud provider APIs

### 2.2 Installation

1. Clone the repository and enter the project directory.

   ```bash
   git clone https://github.com/your-org/fileforge.git
   cd fileforge
   ```

2. Create and activate a virtual environment, then install dependencies.

   ```bash
   python -m venv venv
   source venv/bin/activate # Windows: venv\Scripts\activate
   pip install -r requirements.txt
   ```

3. Copy the sample environment file and fill in your secrets (see Section 3).

   ```bash
   cp .env.example .env
   ```

4. Run migrations. This creates all tables including the new auth tables.

   ```bash
   python manage.py migrate
   ```

5. If you have existing data from v1, migrate legacy owner strings to App records.

   ```bash
   python manage.py migrate_legacy_owners
   ```

6. Start the service (migrates, starts Q2 worker, launches dev server on port 5000).

   ```bash
   ./run.sh
   ```

7. Verify the service is live.

   ```bash
   curl http://localhost:5000/api/health/
   ```

   ```json
   {
     "status": "ok",
     "providers": [
       "cloudinary",
       "google_drive"
     ]
   }
   ```

### 2.3 First Steps After Installation

The typical onboarding flow for a new developer integrating their application:

1. Register a developer account via `POST /auth/register/`.
2. Obtain a JWT access token via `POST /auth/token/`.
3. Create an App via `POST /auth/apps/` — note the `owner_slug` in the response.
4. Create an API key for that app via `POST /auth/apps/{id}/keys/` — copy the `raw_key` immediately, it is shown only once.
5. Use that API key as a Bearer token on all storage API calls (`/api/...`).
6. Register your provider credentials via `POST /api/credentials/`.
7. Start uploading files via `POST /api/files/`.

### 2.4 Production Deployment

For production, use Gunicorn and keep the Q2 worker alive in the background:

```bash
python manage.py migrate --noinput
python manage.py qcluster &
exec gunicorn --bind 0.0.0.0:5000 --workers 2 fileforge.wsgi:application
```

> **PythonAnywhere**
>
> FileForge detects PythonAnywhere automatically. Set `PYTHONANYWHERE_DOMAIN` in your environment and `ALLOWED_HOSTS`, `STATIC_ROOT`, and `MEDIA_ROOT` adjust accordingly.

## 3. Configuration

All configuration is driven by environment variables, typically stored in a `.env` file. python-dotenv loads them automatically on startup.

### 3.1 Core Settings

| Variable | Default | Description |
| --- | --- | --- |
| `SECRET_KEY` | (insecure dev key) | Django `SECRET_KEY`. Must be set to a strong random value in production. The server will refuse to start with a RuntimeError if `DJANGO_DEBUG` is 0 and this variable is not set. |
| `DJANGO_DEBUG` | 1 | Set to 0 in production. |
| `FILEFORGE_MAX_UPLOAD_SIZE` | 104857600 (100 MB) | Hard limit on file size accepted by `POST /api/files/`. |
| `FILEFORGE_DEFAULT_MAX_SYNC_SIZE` | 5242880 (5 MB) | Files larger than this threshold are redirected to the direct-upload flow. |
| `FILEFORGE_TEMP_DIR` | `{BASE_DIR}/tmp_uploads` | Directory where incoming files are buffered to disk before provider upload. |
| `FILEFORGE_Q_WORKERS` 2 |  | Number of Django-Q2 background worker threads. |
| `FILEFORGE_Q_SYNC` 0 |  | Set to 1 to run background tasks synchronously — useful in tests. |

### 3.2 JWT Settings

> **New in v2.0**
>
> These settings control the SimpleJWT token lifetimes for the developer management API.

| Variable | Default | Description |
| --- | --- | --- |
| `JWT_ACCESS_MINUTES` | 30 | Lifetime of an access token in minutes. |
| `JWT_REFRESH_DAYS` | 7 | Lifetime of a refresh token in days. Rotation is enabled — each refresh issues a new pair and blacklists the old refresh token. |

### 3.3 Google Credentials

Storage is **strictly bring-your-own-credentials**. Google Drive credentials are registered per app via `POST /api/credentials/`; environment variables are **never** used as a fallback for storage operations. Each app must supply one complete authentication mode:

- OAuth2: `oauth2_client_id`, `oauth2_client_secret`, and `oauth2_refresh_token` (all three), or
- Service account: `service_account_json` **or** `service_account_file`.

Partial sets are rejected with a 400 that names the missing fields.

The only Google environment variables the backend reads are the service-account pair used by the Sheets module:

| Variable | Required | Description |
| --- | --- | --- |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | One of the two | Service account key JSON. Used by the Sheets module only. |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | One of the two | Path to the service account key JSON file. Used by the Sheets module only. |

`GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN`, and `GOOGLE_DRIVE_FOLDER_ID` are no longer used as storage defaults. Configure the equivalent per-app credential fields instead (see Section 8.2).

### 3.4 Cloudinary Credentials

Cloudinary credentials are registered per app via `POST /api/credentials/`. Environment variables (`CLOUDINARY_URL`, `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`) are **not** used as storage fallbacks. Each app must store either a `url` or the full `cloud_name` + `api_key` + `api_secret` triple.

### 3.5 Per-Provider Sync Size Overrides

```bash
FILEFORGE_GOOGLE_DRIVE_MAX_SYNC_SIZE=5242880 # 5 MB
FILEFORGE_CLOUDINARY_MAX_SYNC_SIZE=10485760 # 10 MB
```

### 3.6 Per-App Credentials (Required)

FileForge does **not** fall back to environment-level storage credentials. Every app must register a complete credential set for each provider it uses via `POST /api/credentials/`. At request time only the credential row belonging to the authenticated app's `owner_slug` is used.

- **Missing credentials** → `400` with `No '<provider>' credentials are configured for this app.`
- **Incomplete credentials** → `400` naming the missing fields (for example, a Google Drive OAuth2 set missing `oauth2_refresh_token`, or a Cloudinary set missing `api_secret`).
- **Credentials are isolated per app** — one app's credentials are never visible to or used by another app.

`POST /api/files/` validates credentials before creating a `File` row or queueing a background upload. `POST /api/files/direct-upload/` validates them before issuing an upload ticket. All other provider operations fail with `400` when credentials are missing or incomplete.

## 4. Authentication & Ownership

> **Changed in v2.0 / v2.1**
>
> The honour-system `X-App-Owner` header has been fully removed. Owner identity is derived exclusively from the authenticated API key's App `owner_slug`. There is no header-based fallback. All requests to the storage API (`/api/`) must supply a valid API key, except the public `/api/health/` and `/api/providers/` discovery endpoints.

### 4.1 Developer Accounts (JWT)

Developers who manage Apps and API keys authenticate using JSON Web Tokens issued by SimpleJWT. The typical flow is:

1. Register: `POST /auth/register/`
2. Obtain tokens: `POST /auth/token/` — returns access (30 min) and refresh (7 days) tokens.
3. Use: include `Authorization: Bearer <access_token>` on all `/auth/` management requests.
4. Refresh: `POST /auth/token/refresh/` — returns a new pair and blacklists the old refresh token.

The token response includes email and `full_name` fields alongside the standard access and refresh tokens for frontend convenience.

### 4.2 App API Keys (Storage API)

External servers that call the storage API (`/api/...`) authenticate with API keys. Key properties:

- **Format:** `ffk_<40 random chars>` — the `ffk_` prefix makes keys identifiable in logs and code.
- **Storage:** Only the SHA-256 hash is stored. The raw key is shown exactly once on creation and cannot be recovered.
- **Header:** `Authorization: Bearer ffk_<token>`
- **Rotation:** Create a new key, deploy it, then revoke the old one. No downtime required.
- **Expiry:** Optional. Set `expires_at` on creation for time-limited keys.
- **Tracking:** `last_used_at` is updated on every successful authentication.

> **Security**
>
> Never expose FileForge API keys to browsers or end users. Always make storage API calls server-side from your backend and inject the key there. An API key grants full read/write access to its App's data.

### 4.3 Owner Scoping

Every File and `StorageCredential` row has an owner column. For API-key-authenticated requests, this is automatically set to the `owner_slug` of the API key's App — a stable random string generated when the App was created. There is no way for one App to read or write another App's data.

The `owner_slug` is intentionally opaque and immutable. It is not the App's name or ID — renaming an App does not affect its slug, so existing file records always resolve correctly.

### 4.4 Multi-Tenant Usage

Multiple independent applications can share a single FileForge instance. Each registers its own developer account, creates its own App, and uses its own API keys. Isolation is enforced at the database layer — all queries include a WHERE owner = `<slug>` filter derived from the authenticated API key.

### 4.5 Permission Classes

| Class | Used on | Requirement |
| --- | --- | --- |
| `IsAuthenticatedApp` | `/api/` storage endpoints | Request authenticated by `ApiKeyAuthentication` (`request.auth` is an `ApiKey` instance). |
| `IsAuthenticatedDeveloper` | `/auth/` management endpoints | Request authenticated by `JWTAuthentication`. Verifies `request.user` is a `DeveloperUser` instance and `request.auth` is not an `ApiKey`. |
| `IsAppOwner` | Object-level checks | The `ApiKey`'s App `owner_slug` matches the object's owner field. Used to prevent cross-app data access. |

## 5. Management API Reference (`/auth/`)

All management endpoints are authenticated with JWT. Include `Authorization: Bearer <access_token>` on every request. The registration and token endpoints are public.

### 5.1 Registration

#### `POST /auth/register/`

Creates a new developer account. Public — no authentication required.

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `email` | string | Yes | Must be unique across all developer accounts. |
| `password` | string | Yes | Minimum 8 characters. Validated against Django's password validators. |
| `password_confirm` | string | Yes | Must match password. |
| `full_name` | string | No | Display name. Can be updated later via `PATCH /auth/me/`. |

**Request**

```http
POST /auth/register/ HTTP/1.1
Content-Type: application/json

{
  "email": "alice@example.com",
  "full_name": "Alice Dev",
  "password": "StrongPass123!",
  "password_confirm": "StrongPass123!"
}
```

**Response — 201 Created**

```json
{
  "id": 1,
  "email": "alice@example.com",
  "full_name": "Alice Dev",
  "date_joined": "2026-04-27T09:00:00Z"
}
```

### 5.2 Tokens

#### `POST /auth/token/`

Obtain a JWT access/refresh pair. Public.

**Request**

```http
POST /auth/token/ HTTP/1.1
Content-Type: application/json

{ "email": "alice@example.com", "password": "StrongPass123!" }
```

**Response — 200 OK**

```json
{
  "access": "<short-lived JWT>",
  "refresh": "<long-lived JWT>",
  "email": "alice@example.com",
  "full_name": "Alice Dev"
}
```

#### `POST /auth/token/refresh/`

Exchange a refresh token for a new access/refresh pair. The old refresh token is blacklisted immediately.

**Request**

```http
POST /auth/token/refresh/ HTTP/1.1
Content-Type: application/json

{ "refresh": "<refresh_token>" }
```

**Response — 200 OK**

```json
{
  "access": "<new_access_token>",
  "refresh": "<new_refresh_token>"
}
```

### 5.3 Developer Profile

#### `GET /auth/me/`

Returns the authenticated developer's profile.

**Request**

```http
GET /auth/me/ HTTP/1.1
Authorization: Bearer <access_token>
```

**Response — 200 OK**

```json
{
  "id": 1,
  "email": "alice@example.com",
  "full_name": "Alice Dev",
  "date_joined": "2026-04-27T09:00:00Z"
}
```

#### `PATCH /auth/me/`

Update `full_name`. Email cannot be changed.

**Request**

```http
PATCH /auth/me/ HTTP/1.1
Authorization: Bearer <access_token>
Content-Type: application/json

{ "full_name": "Alice Smith" }
```

#### `POST /auth/me/change-password/`

**Request**

```http
POST /auth/me/change-password/ HTTP/1.1
Authorization: Bearer <access_token>
Content-Type: application/json

{ "current_password": "StrongPass123!", "new_password": "NewStrong456!" }
```

**Response — 200 OK**

```json
{
  "detail": "Password updated."
}
```

### 5.4 Apps

#### `GET /auth/apps/`

Lists all Apps owned by the authenticated developer.

**Response — 200 OK**

```json
[
  {
    "id": 1,
    "name": "My SaaS App",
    "description": "Production integration",
    "owner_slug": "app_xk3m9pq7rz1c",
    "is_active": true,
    "api_key_count": 2,
    "created_at": "2026-04-27T09:00:00Z",
    "updated_at": "2026-04-27T09:00:00Z"
  }
]
```

#### `POST /auth/apps/`

Creates a new App. The `owner_slug` is auto-generated and immutable.

**Request**

```http
POST /auth/apps/ HTTP/1.1
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "name": "My SaaS App",
  "description": "Production integration"
}
```

**Response — 201 Created**

```json
{
  "id": 1,
  "name": "My SaaS App",
  "owner_slug": "app_xk3m9pq7rz1c",
  "is_active": true,
  "api_key_count": 0,
  ...
}
```

#### `GET /auth/apps/{id}/`

Retrieves a single App. Returns 404 if the App belongs to a different developer.

#### `PATCH /auth/apps/{id}/`

Updates name, description, or `is_active`. The `owner_slug` field is read-only and ignored if submitted.

#### `DELETE /auth/apps/{id}/`

Deletes the App and all its API keys. Returns 204 No Content. Note: File and `StorageCredential` rows are NOT deleted — historical data is preserved with its `owner_slug`.

### 5.5 API Keys

#### `GET /auth/apps/{id}/keys/`

Lists all API keys for an App. The raw key is never included in list responses — only the `key_prefix` (first 8 characters) is shown for identification.

**Response — 200 OK**

```json
[
  {
    "id": 1,
    "app": 1,
    "app_name": "My SaaS App",
    "name": "production server",
    "key_prefix": "ffk_xK3m",
    "is_active": true,
    "last_used_at": "2026-04-28T07:30:00Z",
    "expires_at": null,
    "created_at": "2026-04-27T09:00:00Z"
  }
]
```

#### `POST /auth/apps/{id}/keys/`

Creates a new API key. The `raw_key` field is present in this response only — it cannot be retrieved afterwards. Copy it immediately.

**Request**

```http
POST /auth/apps/1/keys/ HTTP/1.1
Authorization: Bearer <access_token>
Content-Type: application/json

{
  "name": "production server",
  "expires_at": null
}
```

**Response — 201 Created**

```json
{
  "id": 1,
  "name": "production server",
  "key_prefix": "ffk_xK3m",
  "raw_key": "ffk_xK3mAbc123... ← shown ONCE, copy now",
  "expires_at": null,
  "created_at": "2026-04-27T09:00:00Z"
}
```

> **raw_key is shown once**
>
> After this response, the raw key cannot be recovered. Only the SHA-256 hash is stored in the database. If a key is lost, revoke it and create a new one.

#### `POST /auth/apps/{id}/keys/{key_id}/revoke/`

Marks a key as inactive. The key immediately stops authenticating. Returns 200 with a confirmation message.

**Response — 200 OK**

```json
{
  "detail": "API key revoked."
}
```

## 6. Storage API Reference (`/api/`)

Authenticated storage endpoints require a valid API key in the Authorization header:

```http
Authorization: Bearer ffk_<your_api_key>
```

Exceptions: `GET /api/health/` and `GET /api/providers/` are public and require no authentication.

The owner is resolved automatically from the API key's App. The `X-App-Owner` header is not supported and has no effect.

### 6.1 Health Check

#### `GET /api/health/`

Public — no authentication required. Returns liveness status and registered providers.

**Response — 200 OK**

```json
{
  "status": "ok",
  "providers": [
    "cloudinary",
    "google_drive"
  ]
}
```

### 6.2 Providers

#### `GET /api/providers/`

Public — no authentication required. Provider capabilities are global and contain no App-specific data.

**Response — 200 OK**

```json
{
  "providers": [
    {
      "name": "cloudinary",
      "supports_direct_upload": true,
      "supports_folders": true,
      "supports_collections": true
    },
    {
      "name": "google_drive",
      "supports_direct_upload": true,
      "supports_folders": true,
      "supports_collections": false
    }
  ]
}
```

### 6.3 Credentials

#### `GET /api/credentials/`

Lists credentials stored for the App whose API key was used.

**Request**

```http
GET /api/credentials/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

**Response — 200 OK**

```json
[{ "id": 1, "owner": "app_xk3m9pq7rz1c", "provider": "cloudinary", "credentials": { ... }, ... }]
```

#### `POST /api/credentials/`

Creates or upserts (updates on conflict) credentials for a provider, scoped to the calling App.

> Credentials are required. Storage operations for a provider fail with `400` when that App has no stored credentials or an incomplete set. Environment variables are **not** used as a fallback, and credentials belonging to other Apps are never used.

**Request**

```http
POST /api/credentials/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "provider": "cloudinary",
  "credentials": { "cloud_name": "my-cloud", "api_key": "123", "api_secret": "secret" },
  "is_default": true
}
```

#### `GET /api/credentials/{id}/`

Retrieves a single credential. Returns 404 if owned by a different App.

#### `PATCH / PUT /api/credentials/{id}/`

Updates a credential. PATCH is partial; PUT replaces all fields.

#### `DELETE /api/credentials/{id}/`

Deletes a credential record. Returns 204 No Content.

### 6.4 Files — List & Upload

#### `GET /api/files/`

Lists all file records for the calling App. Accepts optional query parameters: `?provider=`, `?folder=`, `?collection_id=`.

**Request**

```http
GET /api/files/?provider=cloudinary HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

**Response — 200 OK**

```json
[
  {
    "id": 42,
    "name": "photo.jpg",
    "size": 204800,
    "content_type": "image/jpeg",
    "provider": "cloudinary",
    "provider_file_id": "photo",
    "url": "https://res.cloudinary.com/my-cloud/image/upload/photo.jpg",
    "status": "completed",
    "error_message": "",
    "owner": "app_xk3m9pq7rz1c",
    "metadata": {
      "resource_type": "image",
      "bytes": 204800
    },
    "upload_strategy": "async",
    "created_at": "2026-04-27T12:00:00Z",
    "updated_at": "2026-04-27T12:00:05Z"
  }
]
```

#### `POST /api/files/` — Upload

Accepts a multipart upload for files at or below the provider's sync threshold (default 5 MB). The optional mode field controls whether the response is returned immediately (async, default) or only after the upload completes (sync).

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `file` | File (multipart) | Yes | The file to upload. |
| `provider` | string | Yes | "cloudinary" or "`google_drive`" (or any registered provider). |
| `name` | string | No | Override filename. Defaults to the original filename. |
| `folder` | string | No | Upload to a specific folder path (e.g., "products/shoes"). Creates the folder if it doesn't exist. |
| `collection_id` | string | No | Add the file to a collection after upload (e.g., "12345"). |
| `mode` | string | No | Upload execution mode. "async" (default): queue the upload and return 202 immediately with status "pending"; poll `GET /api/files/{id}/` for the final result. "sync": block until the provider upload finishes and return 200 with the completed File in a single response. Only valid for files at or below the provider's sync size threshold. |

**Request**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----B

------B
Content-Disposition: form-data; name="file"; filename="report.pdf"
Content-Type: application/pdf

<binary data>
------B
Content-Disposition: form-data; name="provider"

cloudinary
------B--
```

**Request — Upload to a specific folder**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----B

------B
Content-Disposition: form-data; name="file"; filename="shoe-photo.jpg"
Content-Type: image/jpeg

<binary data>
------B
Content-Disposition: form-data; name="provider"

cloudinary
------B
Content-Disposition: form-data; name="folder"

products/shoes
------B--
```

**Request — Upload and add to a collection**

```http
POST /api/files/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: multipart/form-data; boundary=----B

------B
Content-Disposition: form-data; name="file"; filename="banner.png"
Content-Type: image/png

<binary data>
------B
Content-Disposition: form-data; name="provider"

cloudinary
------B
Content-Disposition: form-data; name="collection_id"

12345
------B--
```

**Response — 202 Accepted**

```json
{ "id": 43, "status": "pending", "owner": "app_xk3m9pq7rz1c", ... }
```

When mode is "async" (default), poll `GET /api/files/{id}/` until status is "completed" or "failed". When mode is "sync", the response below is returned directly with status "completed" and HTTP 200, or HTTP 502 if the provider upload failed.

**Response — 200 OK (mode: "sync", upload succeeded)**

```json
{ "id": 43, "name": "report.pdf", "status": "completed", "provider_file_id": "report", "url": "https://res.cloudinary.com/my-cloud/raw/upload/report.pdf", "upload_strategy": "sync", ... }
```

**Response — 502 Bad Gateway (mode: "sync", provider upload failed)**

```json
{ "detail": "Cloudinary credentials invalid.", "file": { "id": 43, "status": "failed", ... } }
```

**Error — 413 file exceeds hard limit**

```json
{
  "detail": "File exceeds maximum upload size of 104857600 bytes."
}
```

**Error — 413 file too large for sync flow**

```json
{
  "detail": "File is too large for sync upload on this provider; use POST /api/files/direct-upload/ instead.",
  "provider": "cloudinary",
  "size": 12582912
}
```

### 6.5 Files — Detail, Rename, Delete

#### `GET /api/files/{id}/`

Poll this endpoint after a 202 response to check upload status. Returns 404 if the file belongs to a different App.

**File status lifecycle**

```text
pending → uploading → completed
                      ↘ failed (check error_message)
```

#### `PATCH /api/files/{id}/`

Renames a file. FileForge updates both the database record and the file's name/`public_id` on the provider.

**Request**

```http
PATCH /api/files/43/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{ "name": "q1-report-final.pdf" }
```

#### `DELETE /api/files/{id}/`

Deletes the database record and the underlying object from the provider. Returns 204 No Content.

### 6.6 Direct Upload

Use for files above the provider's sync threshold. The file bytes never touch the FileForge server.

#### Step 1 — `POST /api/files/direct-upload/`

| Field | Type | Required | Description |
| --- | --- | --- | --- |
| `name` | string | Yes | Filename on the provider. |
| `provider` | string | Yes | Provider name. |
| `size` | integer | Yes | File size in bytes. |
| `content_type` | string | No | MIME type. |

**Request**

```http
POST /api/files/direct-upload/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{ "name": "large-video.mp4", "provider": "cloudinary", "size": 52428800, "content_type": "video/mp4" }
```

**Response — 201 Created (Cloudinary)**

```json
{
  "file_id": 44,
  "upload_url": "https://api.cloudinary.com/v1_1/my-cloud/video/upload",
  "method": "POST",
  "fields": {
    "timestamp": "...",
    "public_id": "large-video",
    "api_key": "...",
    "signature": "..."
  },
  "headers": {},
  "expires_in": null,
  "provider_ref": {
    "public_id": "large-video",
    "resource_type": "video"
  }
}
```

**Response — 201 Created (Google Drive)**

```json
{
  "file_id": 45,
  "upload_url": "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=xyz",
  "method": "PUT",
  "fields": {},
  "headers": {
    "Content-Type": "video/mp4"
  },
  "provider_ref": {
    "path": "large-video.mp4"
  }
}
```

**Step 2 — Client uploads to provider**

Upload directly using the ticket values. For Cloudinary: multipart POST with fields as form data. For Google Drive: PUT with the file body.

```javascript
// Cloudinary
const form = new FormData();
Object.entries(ticket.fields).forEach(([k,v]) => form.append(k, v));
form.append('file', fileBlob);
await fetch(ticket.upload_url, { method: 'POST', body: form });
// Google Drive
await fetch(ticket.upload_url, { method: 'PUT', headers: ticket.headers, body: fileBlob });
```

#### Step 3 — `POST /api/files/direct-upload/complete/`

**Request**

```http
POST /api/files/direct-upload/complete/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Content-Type: application/json

{
  "file_id": 44,
  "provider_file_id": "large-video",
  "provider_response": { "public_id": "large-video", "secure_url": "https://...", "resource_type": "video", "bytes": 52428800 }
}
```

**Response — 200 OK**

```json
{ "id": 44, "status": "completed", "url": "https://res.cloudinary.com/...", ... }
```

### 6.7 File Streaming

#### `GET /api/files/{id}/stream/`

Proxies the file bytes from its provider through FileForge to the caller. Supports HTTP Range requests so audio and video players can seek within files. All providers have a streaming implementation; Google Drive uses native 5 MB chunked streaming.

| Header | Required | Description |
| --- | --- | --- |
| `Authorization` | Yes | Bearer `ffk_<api_key>` |
| `Range` | No | Byte range, e.g. bytes=0-1048575. If omitted, the full file is returned. |

**Request — full file**

```http
GET /api/files/43/stream/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
```

**Response — 200 OK**

```http
Content-Type: audio/mpeg
Content-Length: 8388608
Accept-Ranges: bytes
Content-Disposition: inline; filename="track.mp3"

<binary file bytes>
```

**Request — byte range**

```http
GET /api/files/43/stream/ HTTP/1.1
Authorization: Bearer ffk_xK3mAbc123...
Range: bytes=0-1048575
```

**Response — 206 Partial Content**

```http
HTTP/1.1 206 Partial Content
Content-Type: audio/mpeg
Content-Range: bytes 0-1048575/8388608
Content-Length: 1048576
Accept-Ranges: bytes
```

**Error — file not yet uploaded**

```http
HTTP/1.1 404 Not Found

{ "detail": "File has no provider ID yet (upload may still be pending)." }
```

To check whether a provider supports native streaming, inspect the `supports_streaming` field in `GET /api/providers/`.

## 7. Upload Flow Guide

### 7.1 Choosing the Right Flow

| File size | Flow | Endpoints |
| --- | --- | --- |
| ≤ provider sync threshold (default 5 MB) | Async upload (queue, poll) | `POST /api/files/` (mode: "async", default) |
| ≤ provider sync threshold, want single round-trip | Sync upload (block, no polling) | `POST /api/files/` (mode: "sync") |
| > provider sync threshold | Direct upload | `POST /api/files/direct-upload/` then /complete/ |
| Unknown at call time | Check 413 response | If 413 returned with direct-upload hint, switch flows |

### 7.2 Async Upload — Full Flow

1. `POST /api/files/` with file as multipart form data and mode: "async" (or omit — async is the default).
2. Receive 202 Accepted with the File record (status: "pending").
3. Poll `GET /api/files/{id}/` at intervals (e.g. every 2 seconds with exponential back-off).
4. When status becomes "completed", use the url field. If "failed", read `error_message`.

### 7.3 Sync Upload — Full Flow

Use this flow when you want a single round-trip with no polling. The web worker blocks until the provider upload completes, then returns the final File state. Only valid for files at or below the provider's sync size threshold.

1. `POST /api/files/` with file as multipart form data and mode: "sync".
2. Receive 200 OK with the File record already at status: "completed" and a populated url. No polling required.
3. If the provider rejects the upload, the response is 502 Bad Gateway with a detail message and the failed File record embedded in the body. The File row is still persisted and queryable via `GET /api/files/{id}/`.

### 7.4 Direct Upload — Full Flow

1. `POST /api/files/direct-upload/` with name, provider, size, `content_type`.
2. Receive 201 Created with `file_id`, `upload_url`, method, fields, headers.
3. Upload directly to `upload_url` using the returned credentials.
4. `POST /api/files/direct-upload/complete/` with `file_id` and provider response data.
5. Receive completed File record with status: "completed".

### 7.5 File Status Reference

| Status | Meaning |
| --- | --- |
| pending | File record created; background upload queued. |
| uploading | Background worker is transferring bytes to the provider. |
| completed | Upload succeeded. `provider_file_id` and url are populated. |
| failed | Upload failed. Check `error_message`. The temp file has been deleted. |

## 8. Provider Guide

### 8.1 Cloudinary

**Credentials**

Cloudinary credentials are stored per app via `POST /api/credentials/`, not as environment variables. Send either a URL string or the individual values:

```json
// Option A — URL string
{ "provider": "cloudinary", "credentials": { "url": "cloudinary://api_key:api_secret@cloud_name" } }

// Option B — individual values
{
  "provider": "cloudinary",
  "credentials": {
    "cloud_name": "my-cloud",
    "api_key": "123456789012345",
    "api_secret": "my-api-secret"
  }
}
```

Partial sets are rejected; provide the URL or all three individual values.

**Optional credential fields**

| Field | Description |
| --- | --- |
| `folder` | Folder prefix prepended to all uploads (e.g. "uploads/avatars"). |
| `resource_type` | "auto" (default), "image", "video", or "raw". |

- Cloudinary's destroy API does not accept `resource_type`: "auto" — FileForge defaults to "image" for delete and rename. Set `resource_type` explicitly in credentials for non-image files.
- The direct-upload ticket uses a signed form POST. Do not cache the ticket — signatures expire.

### 8.2 Google Drive

Each app must store exactly one **complete** authentication mode. Partial sets are rejected, and there is no environment fallback.

**Authentication Mode A — OAuth2 Refresh Token (personal Drive accounts)**

Use this mode to upload into a personal Google Drive account (your own or a shared one you have authorized access to).

1. In Google Cloud Console, create an OAuth2 client ID of type *Desktop application*.
2. Run the bundled helper script to perform the one-time authorization flow and obtain a refresh token:

   ```bash
   python generate_google_token.py
   ```

3. Store all three OAuth2 values as per-app credentials via `POST /api/credentials/`:

   ```json
   {
     "provider": "google_drive",
     "credentials": {
       "oauth2_client_id": "<client id>",
       "oauth2_client_secret": "<client secret>",
       "oauth2_refresh_token": "<refresh token>"
     }
   }
   ```

The access token is refreshed automatically whenever it expires — no manual intervention required.

**Authentication Mode B — Service Account (Workspace / shared drives)**

Use this mode for Google Workspace or when you need to upload into a shared drive owned by a service account.

1. In Google Cloud Console, create a service account.
2. Share the target Drive folder with the service account email address.
3. Download a JSON key file.
4. Store the service account and optional folder as per-app credentials via `POST /api/credentials/`:

   ```json
   {
     "provider": "google_drive",
     "credentials": {
       "service_account_json": "<key JSON string or object>",
       "folder_id": "<target folder id>"
     }
   }
   ```

   Alternatively, set `service_account_file` to a filesystem path.
   Note: the service-account environment variables in Section 3.3 are used by the Sheets module, **not** as a storage fallback.
- Files uploaded without `folder_id` go to the service account root — not visible to humans in Drive.

**Credential fields (per app via `POST /api/credentials/`)**

| Field | Auth mode | Required |
| --- | --- | --- |
| `oauth2_client_id` | OAuth2 | With the other two OAuth2 fields |
| `oauth2_client_secret` | OAuth2 | With the other two OAuth2 fields |
| `oauth2_refresh_token` | OAuth2 | With the other two OAuth2 fields |
| `service_account_json` | Service account | One of the two service-account fields |
| `service_account_file` | Service account | One of the two service-account fields |
| `folder_id` | Both | Optional |

**Upload behaviour**

All uploads use 5 MB resumable chunks over Google's Drive REST API through a `requests`-based authorized session. This keeps large file uploads reliable and restartable, and works through the PythonAnywhere free-tier proxy (which `httplib2`/`googleapiclient` cannot use).

**Streaming**

The Google Drive provider implements native chunked streaming (`supports_streaming`: true). Use `GET /api/files/{id}/stream/` to proxy file bytes through FileForge. The endpoint honours HTTP Range headers, enabling audio and video players to seek within files. See section 6.7 for full endpoint documentation.

**Folder utilities**

The provider exposes a `find_or_create_folder`(name, `parent_id`) helper that looks up a Drive folder by name under a given parent and creates it if absent. This is useful when calling the provider directly to build folder hierarchies before uploading.

**Direct upload**

For direct upload, the client PUTs the file body to the resumable session URL from the ticket. After upload, call /complete/ with the Drive file ID in `provider_file_id`.

### 8.3 Adding a Custom Provider

1. Create `storage/providers/my_provider.py` — subclass `BaseStorageProvider`:

   ```python
   from .base import BaseStorageProvider, UploadResult
   
   
   class MyProvider(BaseStorageProvider):
       name = "my_provider"
       supports_direct_upload = False
       supports_streaming = False  # set True if stream() is overridden
   
       def upload(self, file, path, *, content_type=None, size=None, **kwargs):
           # call your SDK here
           return UploadResult(provider_file_id='...', url='...')
   
       def download(self, file_id, **kwargs): ...
       def delete(self, file_id, **kwargs): ...
       def update(self, file_id, **kwargs): ...
       def get_url(self, file_id, **kwargs): ...
   
       # Optional: override stream() for chunked Range-aware delivery
       def stream(self, file_id, *, start=0, end=None, **kwargs):
           # yield byte chunks; honour start/end byte offsets
           yield self.download(file_id)[start:end + 1 if end else None]
   ```

If `supports_streaming` is True, the file is eligible for `GET /api/files/{id}/stream/` with Range support. If it is False (the default), the base class fall-back implementation is used, which loads the full file into memory via download() before slicing — fine for small files.

2. Register it in `storage/providers/registry.py` inside `register_default_providers`():

   ```python
   from .my_provider import MyProvider
   
   if "my_provider" not in registry:
       registry.register("my_provider", MyProvider)
   ```

3. Override `validate_credentials()` in the provider to reject missing or incomplete credential sets. Credentials are stored per app and supplied at runtime through `POST /api/credentials/`; do **not** add environment-level fallbacks.

No views, serializers, or services need to change.

### 8.4 Google Sheets

Google Sheets lets an App read and write the rows of a Google Sheet through the API. Sheet endpoints are managed per App under `/auth/` (JWT) and accessed by slug under `/api/`.

**Management endpoints**

| Method | Endpoint | Auth | Description |
| --- | --- | --- | --- |
| GET/POST | `/auth/apps/{app_id}/sheets/` | JWT | List or create sheet endpoints |
| GET/PATCH/DELETE | `/auth/apps/{app_id}/sheets/{id}/` | JWT | Manage a sheet endpoint |
| GET | `/auth/apps/{app_id}/sheets/service-account/` | JWT | Get the service-account email |

**Data endpoints**

| Method | Endpoint | Auth | Description |
| --- | --- | --- | --- |
| GET/POST | `/api/sheets/{slug}/` | Public/API key | Read or append sheet rows |
| GET/PUT/DELETE | `/api/sheets/{slug}/{row_id}/` | Public/API key | Read, update, or delete a row |

Public `GET` requests are anonymous unless `read_requires_key=true`. Writes and keyed reads require the owning App's API key.

**Query parameters**

| Parameter | Default | Description |
| --- | --- | --- |
| `limit` | `100` | Page size, capped by `SHEETS_MAX_LIMIT` (default `1000`). |
| `offset` | `0` | Number of filtered rows to skip. |
| any header name | — | Case-insensitive exact-match filter on that column. Unknown columns return `400` with the valid column names. |

**Errors**

Responses use DRF's standard shape (`{"detail": "..."}`).

| Condition | Status |
| --- | --- |
| Endpoint not found or inactive | `404` |
| Method disabled on the endpoint | `405` |
| Missing or invalid key | `401` |
| Valid key belonging to another App | `403` |
| Invalid body, unknown column, bad pagination | `400` |
| Row not found | `404` |
| Body or sheet too large | `413` |
| Write-lock timeout | `409` |
| Throttled | `429` |
| Google unreachable or permission error | `502` |
| Google timeout | `504` |
| Google quota exhausted | `503` |

**Behaviour and limitations**

- The `_id` value is the sheet row number, starting at 2. It shifts after deletes, so previously returned ids may point at different rows.
- All values are strings; there is no type inference.
- Writes use Google Sheets `RAW` input mode, which prevents formulas supplied through the API from being executed.
- Anonymous reads expose the sheet to anyone with the endpoint URL. Slugs are not secret.
- Public sheet reads depend on Google's CSV export and may be rate-limited by Google.
- Writes require the service account to have Editor access. Heavy write traffic is bounded by Google's Sheets API quotas.
- All outbound Google calls use `SHEETS_HTTP_TIMEOUT` (default 10 seconds).

**Environment variables**

| Variable | Purpose |
| --- | --- |
| `SHEETS_CACHE_TTL` | Sheet row cache lifetime; default `30` seconds |
| `SHEETS_ANON_RATE` | Anonymous read throttle; default `120/min` |
| `SHEETS_KEY_RATE` | Keyed request throttle; default `600/min` |
| `SHEETS_WRITE_RATE` | Per-endpoint write throttle; default `30/min` |
| `SHEETS_MAX_LIMIT` | Maximum page size; default `1000` |
| `SHEETS_HTTP_TIMEOUT` | Public Sheet HTTP timeout; default `10` seconds |

## 9. Data Models

### 9.1 `DeveloperUser`

> **New in v2.0**
>
> Custom user model (`AUTH_USER_MODEL = "fileforge_auth.DeveloperUser"`). Email is the login field — no username.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | BigAutoField | Primary key. |
| `email` | EmailField | Unique login identifier. |
| `full_name` | CharField | Display name. Optional. |
| `is_active` | BooleanField | Inactive users cannot log in or use their apps' API keys. |
| `is_staff` | BooleanField | Grants Django admin access. |
| `date_joined` | DateTimeField | Auto-set on registration. |

### 9.2 App

> **New in v2.0**
>
> Replaces the `X-App-Owner` string header with a proper database entity. As of v2.1, the `X-App-Owner` header is fully removed — owner identity is always derived from the authenticated API key.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | BigAutoField | Primary key. |
| `developer` | ForeignKey | Owning `DeveloperUser`. CASCADE on delete. |
| `name` | CharField | Human name. Unique per developer. |
| `description` | TextField | Optional notes. |
| `owner_slug` | CharField | Stable random slug (app_<12 chars>). Stored on all File/`StorageCredential` rows. Immutable after creation. |
| `is_active` | BooleanField | Inactive apps' API keys are rejected. |
| `created_at` | DateTimeField | Auto-set on creation. |
| `updated_at` | DateTimeField | Auto-updated on save. |

### 9.3 `ApiKey`

> **New in v2.0**
>
> Only the SHA-256 hash is stored. Raw keys are generated once and never persisted.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | BigAutoField | Primary key. |
| `app` | ForeignKey | Owning App. CASCADE on delete. |
| `name` | CharField | Human label, e.g. "production server". |
| `key_hash` | CharField(64) | SHA-256 hex digest. Unique index. Never exposed in API responses. |
| `key_prefix` | CharField(12) | First 8 characters of the raw key — safe to show in the UI for identification. |
| `is_active` | BooleanField | Revoked keys return 401. |
| `last_used_at` | DateTimeField | Updated on every successful authentication. |
| `expires_at` | DateTimeField | Optional expiry. Null means the key never expires. |
| `created_at` | DateTimeField | Auto-set on creation. |

### 9.4 File

| Field | Type | Notes |
| --- | --- | --- |
| `id` | BigAutoField | Primary key. |
| `name` | CharField(512) | Filename on the provider. |
| `size` | BigIntegerField | File size in bytes. |
| `content_type` | CharField(255) | MIME type. |
| `provider` | CharField(64) | Provider name. |
| `provider_file_id` | CharField(512) | Provider's file ID. Null until upload completes. |
| `url` | URLField | Viewable URL. Null until upload completes. |
| `status` | CharField | pending, uploading, completed, or failed. |
| `error_message` | TextField | Populated on failure. |
| `owner` | CharField(255) | App's `owner_slug`. Scopes the file to an App. |
| `metadata` | JSONField | Provider-specific metadata. |
| `temp_path` | CharField | Path to temp file on disk. Cleared after upload. |
| `upload_strategy` | CharField(16) | "async", "sync", or "direct". |
| `created_at` | DateTimeField | Auto-set on creation. |
| `updated_at` | DateTimeField | Auto-updated on save. |

### 9.5 `StorageCredential`

| Field | Type | Notes |
| --- | --- | --- |
| `id` | BigAutoField | Primary key. |
| `owner` | CharField | App's `owner_slug`. Unique constraint with provider. |
| `provider` | CharField | Provider name. |
| `credentials` | JSONField | Provider-specific credential blob. |
| `is_default` | BooleanField | Informational only; does not enable any environment fallback. |
| `created_at` | DateTimeField | Auto-set on creation. |
| `updated_at` | DateTimeField | Auto-updated on save. |

## 10. Migrating from v1

> **New in v2.0**
>
> If you are upgrading an existing FileForge instance, follow this section carefully.

### 10.1 What Changed

| v1 behaviour | v2 behaviour |
| --- | --- |
| `X-App-Owner` header identifies the caller — no verification. | API key (Bearer `ffk_...`) identifies and authenticates the caller. |
| No developer accounts. | `DeveloperUser` model; register at `POST /auth/register/`. |
| No App concept — owner is a free-form string. | App model with auto-generated `owner_slug`. |
| All API endpoints were unauthenticated (AllowAny). | Storage API requires API key. Management API requires JWT. |
| `X-App-Owner`: default used when no header sent. | Missing API key returns 401/403. The `X-App-Owner` header fallback has been fully removed as of v2.1. |

### 10.2 Upgrade Steps

1. Install the new dependency.

   ```bash
   pip install -r requirements.txt # adds djangorestframework-simplejwt
   ```

2. Add `fileforge_auth` and `rest_framework_simplejwt.token_blacklist` to `INSTALLED_APPS`. Set `AUTH_USER_MODEL = "fileforge_auth.DeveloperUser"`. Add `SIMPLE_JWT` config. (See updated `settings.py`.)
3. Run migrations.

   ```bash
   python manage.py migrate
   ```

4. Migrate legacy owner strings to App records.

   ```bash
   python manage.py migrate_legacy_owners
   ```

This command creates a placeholder `DeveloperUser` and an App with `owner_slug` equal to each distinct owner string found in existing File and `StorageCredential` rows. All historical data automatically resolves to the correct App without any data transformation.

5. Register a real developer account and create a proper App with API keys for each integration.

   ```bash
   # 1. Register
   curl -X POST /auth/register/ -d '{"email":"you@example.com","password":"...","password_confirm":"..."}'
   # 2. Get token
   curl -X POST /auth/token/ -d '{"email":"you@example.com","password":"..."}'
   # 3. Create app
   curl -X POST /auth/apps/ -H "Authorization: Bearer <token>" -d '{"name":"My App"}'
   # 4. Create API key
   curl -X POST /auth/apps/1/keys/ -H "Authorization: Bearer <token>" -d '{"name":"prod"}'
   ```

6. Update all callers to use `Authorization: Bearer ffk_...` instead of `X-App-Owner`. The `X-App-Owner` header is no longer supported and is ignored. Any caller not supplying a valid API key will receive a 401 response.

### 10.3 Owner Resolution

Owner identity is resolved exclusively from the authenticated API key. `_resolve_owner` in `storage/views.py` simply returns `request.auth.app.owner_slug`. There is no header fallback and no default-owner path — every storage API request must carry a valid API key.

## 11. Error Handling

### 11.1 HTTP Status Codes

| Code | Meaning |
| --- | --- |
| 200 OK | Request succeeded. |
| 201 Created | Resource created. |
| 202 Accepted | File upload accepted; background task queued. |
| 204 No Content | Delete succeeded. |
| 400 Bad Request | Validation error, unsupported operation, or bad credentials. |
| 401 Unauthorized | Missing, invalid, revoked, or expired API key or JWT. |
| 403 Forbidden | Valid authentication but insufficient permission. |
| 404 Not Found | Resource not found or belongs to a different App/Developer. |
| 413 Request Entity Too Large | File exceeds `FILEFORGE_MAX_UPLOAD_SIZE` or sync threshold. |
| 502 Bad Gateway | The underlying provider returned an error. |
| 500 Internal Server Error | Unexpected server error. |

### 11.2 Error Response Shape

```jsonc
// Standard errors
{ "detail": "API key is inactive or expired." }

// Validation errors include per-field detail
{
  "password_confirm": ["Passwords do not match."],
  "provider": ["Unknown provider \"s3\". Available: cloudinary, google_drive"]
}
```

### 11.3 Authentication Errors

| Scenario | Response |
| --- | --- |
| No Authorization header on `/api/` endpoint | 401 — A valid API key is required. |
| Bearer token doesn't start with `ffk_` | 401 — Invalid API key. |
| Key hash not found in database | 401 — Invalid API key. |
| Key `is_active` = false | 401 — API key is inactive or expired. |
| Key `expires_at` in the past | 401 — API key is inactive or expired. |
| App `is_active` = false | 401 — This app has been deactivated. |
| Developer `is_active` = false | 401 — Developer account is deactivated. |
| API key used on a `/auth/` endpoint | 401/403 — JWT required; API key auth rejected. |
| JWT used on a `/api/` endpoint | 401/403 — API key required; JWT auth rejected. |

## 12. Background Tasks

### 12.1 Django-Q2 Configuration

Django-Q2 uses an ORM broker — no Redis required. The worker is started in `run.sh` alongside the web server:

```bash
python manage.py qcluster &
```

| Setting | Default | Description |
| --- | --- | --- |
| `workers` | 2 | Parallel worker threads. |
| `timeout` | 600 | Task timeout in seconds. |
| `retry` | 660 | Seconds before a timed-out task is retried. |
| `queue_limit` | 50 | Max queued tasks. |
| `sync` | 0 | Set `FILEFORGE_Q_SYNC=1` for synchronous execution (tests/dev). |
| `save_limit` | 250 | Completed task records to retain in the DB. |

### 12.2 `process_file_upload`

Transitions a File through pending → uploading → completed|failed. Deletes the temp file on completion or failure. If the temp file is missing, the File immediately transitions to failed.

### 12.3 `cleanup_temp_files`

Removes orphaned temp files older than 24 hours. Run manually with:

```bash
python manage.py cleanup_temp --max-age 86400
```

### 12.4 Synchronous Fallback

If no Q2 cluster is running, FileForge falls back to executing `process_file_upload` synchronously in-process. The 202 response is still returned, but the file is already completed (or failed) by the time it arrives. Set `FILEFORGE_Q_SYNC=1` to force this in tests.

## 13. Integration Examples

### 13.1 Complete Onboarding — Python

```python
import requests, time

BASE = 'http://localhost:5000'

# 1. Register developer account
requests.post(f'{BASE}/auth/register/', json={
    'email': 'dev@example.com',
    'password': 'StrongPass123!',
    'password_confirm': 'StrongPass123!'
})

# 2. Obtain JWT
r = requests.post(f'{BASE}/auth/token/',
                  json={'email': 'dev@example.com', 'password': 'StrongPass123!'})
access_token = r.json()['access']
mgmt = {'Authorization': f'Bearer {access_token}'}

# 3. Create an App
app = requests.post(f'{BASE}/auth/apps/', json={'name': 'My App'}, headers=mgmt).json()
app_id = app['id']

# 4. Create an API key — store raw_key immediately!
key_resp = requests.post(f'{BASE}/auth/apps/{app_id}/keys/',
                         json={'name': 'production'}, headers=mgmt).json()
api_key = key_resp['raw_key']  # e.g. ffk_xK3mAbc123...
storage = {'Authorization': f'Bearer {api_key}'}

# 5. Register provider credentials
requests.post(f'{BASE}/api/credentials/', json={
    'provider': 'cloudinary',
    'credentials': {'cloud_name': 'my-cloud', 'api_key': '123', 'api_secret': 'secret'}
}, headers=storage)

# 6. Upload a file
with open('photo.jpg', 'rb') as f:
    resp = requests.post(f'{BASE}/api/files/',
                         data={'provider': 'cloudinary'},
                         files={'file': ('photo.jpg', f, 'image/jpeg')},
                         headers=storage).json()
file_id = resp['id']

# 7. Poll until done
while True:
    rec = requests.get(f'{BASE}/api/files/{file_id}/', headers=storage).json()
    if rec['status'] in ('completed', 'failed'):
        break
    time.sleep(2)

print(rec['url'] if rec['status'] == 'completed' else rec['error_message'])
```

### 13.2 Complete Onboarding — JavaScript

```javascript
const BASE = 'http://localhost:5000';
async function setup() {
  // Register
  await fetch(`${BASE}/auth/register/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'dev@example.com', password: 'Pass123!', password_confirm: 'Pass123!' })
  });
  // Token
  const { access } = await fetch(`${BASE}/auth/token/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'dev@example.com', password: 'Pass123!' })
  }).then(r => r.json());
  const mgmt = { Authorization: `Bearer ${access}`, 'Content-Type': 'application/json' };
  // Create App
  const { id: appId } = await fetch(`${BASE}/auth/apps/`, {
    method: 'POST', headers: mgmt, body: JSON.stringify({ name: 'My App' })
  }).then(r => r.json());
  // Create API key
  const { raw_key } = await fetch(`${BASE}/auth/apps/${appId}/keys/`, {
    method: 'POST', headers: mgmt, body: JSON.stringify({ name: 'prod' })
  }).then(r => r.json());
  return raw_key; // Store this securely!
}
```

### 13.3 Direct Upload (Large File) — JavaScript

```javascript
async function directUpload(file, apiKey) {
  const storage = { Authorization: `Bearer ${apiKey}`, 'Content-Type': 'application/json' };
  // Step 1: get ticket
  const ticket = await fetch(`${BASE}/api/files/direct-upload/`, {
    method: 'POST', headers: storage,
    body: JSON.stringify({ name: file.name, provider: 'cloudinary', size: file.size, content_type: file.type })
  }).then(r => r.json());
  // Step 2: upload to provider
  const form = new FormData();
  Object.entries(ticket.fields).forEach(([k, v]) => form.append(k, v));
  form.append('file', file);
  await fetch(ticket.upload_url, { method: ticket.method, body: form });
  // Step 3: notify FileForge
  return fetch(`${BASE}/api/files/direct-upload/complete/`, {
    method: 'POST', headers: storage,
    body: JSON.stringify({ file_id: ticket.file_id, provider_file_id: ticket.provider_ref.public_id })
  }).then(r => r.json());
}
```

## 14. Security Considerations

### 14.1 API Key Handling

- Store API keys in environment variables or secrets managers — never in source code or version control.
- Treat an API key like a password. If a key is compromised, revoke it immediately via `POST /auth/apps/{id}/keys/{key_id}/revoke/` and issue a replacement.
- Use the `key_prefix` (visible in the key list) to identify which key is in use without exposing the full value.
- Use `expires_at` for time-limited access scenarios such as CI/CD pipelines or contractor integrations.

### 14.2 Never Expose FileForge Directly

FileForge API keys grant full read/write access to the App's data. Never expose them to browsers or end users. Always make storage API calls from your own backend server and inject the API key server-side.

### 14.3 JWT Token Security

- Access tokens expire after 30 minutes (configurable via `JWT_ACCESS_MINUTES`).
- Refresh token rotation is enabled — each refresh blacklists the old refresh token, limiting replay attacks.
- Store JWTs in memory or secure httpOnly cookies. Never in localStorage for sensitive applications.

### 14.4 Credential Storage

Provider credentials stored in `StorageCredential` are saved as plaintext JSON. For production, consider encrypting the credentials column (e.g. with django-cryptography). Environment-level storage fallbacks are intentionally not supported, so every app's secrets live in its own credential row.

### 14.5 Temp File Security

Incoming files are buffered to `FILEFORGE_TEMP_DIR`. Ensure this directory is outside the web root and not accessible via `MEDIA_URL` or `STATIC_URL`.

### 14.6 HTTPS & CSRF

- Run FileForge behind a TLS-terminating proxy in production. Provider credentials and API keys in transit must be protected.
- `CSRF_TRUSTED_ORIGINS` in `settings.py` must include your frontend's origin.
- Server-to-server API key calls are unaffected by CSRF (they use Authorization headers, not cookies).

## 15. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| 401 on every `/api/` request | Missing or wrong API key | Ensure `Authorization: Bearer ffk_...` header is present. Check the key `is_active` and not expired. |
| 401 "API key is inactive or expired" | Key was revoked or has passed its `expires_at` | Create a new key via `POST /auth/apps/{id}/keys/`. |
| 401 on `/auth/me/` when using an API key | API key used on a JWT-only endpoint | Obtain a JWT token via `POST /auth/token/` and use that for `/auth/` endpoints. |
| 403 on `/auth/` endpoints | JWT missing or expired | Re-authenticate via `POST /auth/token/` or refresh via `POST /auth/token/refresh/`. |
| File list returns empty (files exist in DB) | API key belongs to a different App than the one that uploaded the files | Verify the API key's `owner_slug` matches the owner column on the File rows. |
| File stays in "pending" indefinitely | Django-Q2 cluster not running | Start with: `python manage.py qcluster`. Or set `FILEFORGE_Q_SYNC=1` for synchronous execution. |
| File enters "failed" with credential error | Missing or wrong provider credentials | POST updated credentials to `/api/credentials/` and re-upload. |
| 400 "Unknown provider" | Provider not registered or import failed at startup | Check `GET /api/providers/` for registered providers. Review startup logs for ImportError. |
| 502 on /direct-upload/complete/ | Provider rejected finalization (e.g. missing `provider_file_id`) | Inspect the detail field. Ensure `provider_file_id` is included in the complete request. |
| `migrate_legacy_owners` creates no Apps | No unmapped owner strings in existing data | Normal — all owners are already mapped. Safe to run multiple times. |

## 16. Testing

### 16.1 Running the Test Suite

```bash
# Run all tests
python manage.py test fileforge_auth
# Run with verbose output
python manage.py test fileforge_auth --verbosity=2
# Run a specific test class
python manage.py test fileforge_auth.tests.ApiKeyAuthenticationTests
```

### 16.2 Test Coverage

| Test class | What it covers |
| --- | --- |
| ApiKeyModelTests | `ApiKey`.`create_for_app`, `is_valid`, touch, slug generation, hash storage. |
| ApiKeyAuthenticationTests | Valid key auth, invalid/revoked/expired keys, inactive app/developer, `last_used_at` tracking. |
| RegistrationTests | Register success/failure, duplicate email, token obtain, wrong password. |
| MeViewTests | GET/PATCH me, change password, JWT-only access, API key rejection. |
| AppViewTests | App CRUD, developer scoping, duplicate name, slug immutability. |
| ApiKeyViewTests | Key create (`raw_key` once), list (no raw key), revoke, expiry, cross-developer isolation. |
| OwnerResolutionTests | Files/credentials scoped to `owner_slug`, cross-app 404, two-app isolation. |
| HealthViewTests | Health endpoint requires no auth. |

### 16.3 Useful Test Settings

```bash
# settings.py / .env for test runs
FILEFORGE_Q_SYNC=1 # run upload tasks synchronously
DJANGO_DEBUG=1 # use in-memory SQLite
```

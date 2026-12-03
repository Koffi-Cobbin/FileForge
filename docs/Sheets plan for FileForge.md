# Requirements: Sheets API App for FileForge

**Audience:** Django backend developer **Status:** Draft v1.0 **Repo:** github.com/Koffi-Cobbin/FileForge

## 1. Purpose and scope

Add a new Django app, `sheets`, to the existing FileForge project. It lets a developer connect a Google Sheet (public or private) and receive a REST endpoint for that sheet. The developer then configures which HTTP methods (GET, POST, PUT, DELETE) the endpoint allows, and API consumers read and write rows through it.

**In scope**

- Registering a Google Sheet tab as an endpoint, with access validation.
- Per-endpoint method configuration and read-access configuration.
- A data-plane API for listing, reading, creating, updating and deleting rows.
- Caching, rate limiting, error handling, tests and documentation.

**Out of scope (v1)**

- Frontend or dashboard UI.
- Airtable or any non-Google connector.
- Billing, plans and usage metering.
- Widgets, embeds, hosted sites and custom domains.
- OAuth-based per-user Google consent (v1 uses one platform service account).
- Schema/type inference. All cell values are strings in v1.

## 2. Existing system (what to reuse)

FileForge exposes two API surfaces. The new app must follow the same split.

| Surface | Base path | Auth | Used by |
| --- | --- | --- | --- |
| Management | `/auth/` | JWT (`Authorization: Bearer <access>`) | Developers |
| Storage / data | `/api/` | API key (`Authorization: Bearer ffk_...`) | Server-side callers |

Reuse these existing pieces rather than rebuilding them:

- `fileforge_auth.models`: `DeveloperUser`, `App`, `ApiKey`.
- `fileforge_auth.authentication.ApiKeyAuthentication` for `ffk_` keys.
- `fileforge_auth.permissions.IsAuthenticatedDeveloper` for JWT-protected views.
- The environment variables `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_SERVICE_ACCOUNT_FILE`.
- Conventions: explicit `authentication_classes` and `permission_classes` on every view; a service layer that views call instead of calling external APIs directly (as `storage/services/storage_manager.py` does); tests in the app’s `tests.py`.

## 3. Items to verify before coding

These were inferred from the README only. The developer must read the code and confirm each one, then record the answer in the PR description.

| # | Question | Why it matters |
| --- | --- | --- |
| V1 | What field links `App` to its owning `DeveloperUser` (`developer`, `owner`, other)? | Ownership checks in management views |
| V2 | What does `ApiKeyAuthentication` return on success (`request.user`, `request.auth`)? Does it return `None` when no `Authorization` header is sent? | Anonymous reads depend on `None`; key-to-app resolution depends on the return value |
| V3 | Does `IsAuthenticatedDeveloper` verify ownership of an `App`, or only that the user is a developer? | Decides whether ownership must be enforced in the view |
| V4 | What is the configured cache backend? | Multi-worker cache invalidation (see 7.3) |
| V5 | Does `StorageCredential` validate `provider` against the registry? | Only relevant if per-app Google credentials are added later |
| V6 | Which scopes does the Drive provider request for the service account? | Sheets needs its own `spreadsheets` scope |
| V7 | Is a DRF default throttle or pagination class configured globally? | Avoid conflicting behaviour |

## 4. Architecture

```
Developer (JWT) ──► /auth/apps/{app_id}/sheets/ ──► SheetEndpointViewSet ──┐
                                                                            ├──► sheets_manager ──► Google Sheets API
Consumer (public or ffk_) ──► /api/sheets/{slug}/ ──► SheetDataView ───────┘         │
                                                                                      └──► cache
```

App layout:

```
sheets/
├── __init__.py
├── apps.py
├── models.py
├── serializers.py
├── services/
│   ├── __init__.py
│   └── sheets_manager.py
├── views.py
├── urls.py              # data plane
├── management_urls.py   # management
├── admin.py
├── migrations/
└── tests.py
```

Rule: views never call Google directly. All Google and cache logic lives in `sheets_manager`.

## 5. Data model

### 5.1 `SheetEndpoint`

| Field | Type | Notes |
| --- | --- | --- |
| `app` | FK to `fileforge_auth.App`, `on_delete=CASCADE`, `related_name="sheet_endpoints"` | Owner |
| `name` | CharField(100) | Human label |
| `slug` | SlugField, unique, indexed | Public identifier, auto-generated, immutable |
| `spreadsheet_id` | CharField(100) | Parsed from URL, immutable |
| `tab_name` | CharField(100) | Sheet tab to expose |
| `is_public_sheet` | BooleanField, default False | Selects the read path (see 7.1) |
| `allow_get` | BooleanField, default True |  |
| `allow_post` | BooleanField, default False |  |
| `allow_put` | BooleanField, default False |  |
| `allow_delete` | BooleanField, default False |  |
| `read_requires_key` | BooleanField, default False | If True, GET needs a valid `ffk_` key |
| `is_active` | BooleanField, default True | Inactive endpoints return 404 |
| `created_at` / `updated_at` | DateTimeField | auto |

Constraints and indexes: unique on `slug`; index on `(app, created_at)`.

### 5.2 Immutability

`spreadsheet_id`, `slug` and `app` cannot change after creation. `tab_name` and `is_public_sheet` may change, and a change must re-run the access check (FR-8).

## 6. Functional requirements

### 6.1 Management API (JWT, developers)

Base path: `/auth/apps/{app_id}/sheets/`. Authentication: JWT. Permission: `IsAuthenticatedDeveloper`, plus an ownership check that `{app_id}` belongs to the requesting developer. A developer must never see or modify another developer’s endpoints. Return 404 (not 403) for apps that belong to someone else, to avoid leaking existence.

| ID | Requirement |
| --- | --- |
| FR-1 | `POST /auth/apps/{app_id}/sheets/` creates an endpoint from `name`, `sheet_url`, `tab_name`, `is_public_sheet` and optional method flags. |
| FR-2 | The serializer extracts `spreadsheet_id` from `sheet_url` using the pattern `/spreadsheets/d/<id>`. A URL that does not match returns 400 with `{"sheet_url": "Not a valid Google Sheets URL"}`. |
| FR-3 | Before saving, the service verifies the sheet is readable (see 7.1). On failure, return 400 with an actionable message. For private sheets the message must include the service account email. Nothing is saved on failure. |
| FR-4 | `slug` is generated from `name` via `slugify`, falling back to `sheet`. On collision, append `-2`, `-3`, and so on. Slug generation must be safe under concurrent creates (catch `IntegrityError` and retry). |
| FR-5 | The create response includes the full public `endpoint` URL, built with `request.build_absolute_uri`. |
| FR-6 | `GET /auth/apps/{app_id}/sheets/` lists the app’s endpoints. `GET .../{id}/` returns one. |
| FR-7 | `PATCH .../{id}/` updates `name`, `tab_name`, `is_public_sheet`, the four `allow_*` flags, `read_requires_key` and `is_active`. This is how method configuration is done. No separate configuration endpoint is needed. |
| FR-8 | If `tab_name` or `is_public_sheet` changes, re-validate access and invalidate the cache. |
| FR-9 | `DELETE .../{id}/` removes the endpoint and its cache entry. It must not touch the Google Sheet. |
| FR-10 | `GET /auth/apps/{app_id}/sheets/service-account/` returns `{"email": "<service account client_email>"}` so users know whom to share private sheets with. |
| FR-11 | Enabling `allow_post`, `allow_put` or `allow_delete` on a sheet with `is_public_sheet=True` is allowed, but writes still go through the service account (see 7.2) and so require the service account to have Editor access. |

### 6.2 Data API (public or `ffk_` key)

Base path: `/api/sheets/{slug}/`. Authentication class: `ApiKeyAuthentication` only. No JWT, no session.

**Access matrix**

| Method | Endpoint flag required | Credential required |
| --- | --- | --- |
| GET | `allow_get` | None, unless `read_requires_key=True`, in which case a valid `ffk_` key of the owning app |
| POST | `allow_post` | `ffk_` key of the owning app |
| PUT | `allow_put` | `ffk_` key of the owning app |
| DELETE | `allow_delete` | `ffk_` key of the owning app |

Order of checks for every request (this order is part of the contract):

1. Endpoint exists and `is_active` else **404**.
2. Method flag enabled else **405** (with an `Allow` header listing enabled methods).
3. Credential check: missing key where required **401**; valid key belonging to a different app **403**; revoked or invalid key **401**.
4. Input validation **400**.
5. Google call.

| ID | Requirement |
| --- | --- |
| FR-12 | `GET /api/sheets/{slug}/` returns `{"count": <int>, "results": [row, ...]}`. Each row is an object keyed by header names, plus `_id` (the sheet row number, starting at 2). |
| FR-13 | Query params `limit` (default 100, max 1000) and `offset` (default 0) paginate. Invalid values return 400. `count` is the total after filtering, before pagination. |
| FR-14 | Any other query param `?column=value` filters rows by case-insensitive exact match on that column. An unknown column returns 400 listing valid column names. |
| FR-15 | `GET /api/sheets/{slug}/{row_id}/` returns one row or 404. |
| FR-16 | `POST /api/sheets/{slug}/` appends one row. The JSON body is an object keyed by header names. Unknown keys return 400. Missing keys become empty cells. Response: 201 with the created row including `_id`. |
| FR-17 | `PUT /api/sheets/{slug}/{row_id}/` performs a partial update: only keys present in the body change. Unknown keys return 400. A row id that is out of range returns 404. Response: 200 with the updated row. |
| FR-18 | `DELETE /api/sheets/{slug}/{row_id}/` deletes the row. Response: 204. Out-of-range returns 404. |
| FR-19 | The header row (row 1) can never be modified or deleted through the API. `row_id` below 2 returns 400. |
| FR-20 | After any successful write, the cache entry for that endpoint is invalidated. |
| FR-21 | Writes to one spreadsheet must be serialised (see 7.4). |

**Sample error body (all errors use DRF’s default shape):** `{"detail": "..."}` for single errors and `{"field": ["..."]}` for validation errors.

## 7. Google integration requirements

### 7.1 Reading

| Mode | Mechanism |
| --- | --- |
| `is_public_sheet=True` | HTTP GET to `https://docs.google.com/spreadsheets/d/{id}/gviz/tq?tqx=out:csv&sheet={tab}` with a 10 second timeout. Tab name must be URL-encoded. Parse with the `csv` module. |
| `is_public_sheet=False` | Sheets API `spreadsheets.values.get` with the service account, range = tab name. |

Requirements:

- Treat an empty sheet as zero rows. The first row is always headers.
- Pad short rows with empty strings so every row has every header.
- Duplicate or blank header names must be rejected at creation with a 400 explaining the problem, because they make keyed access ambiguous.
- Wrap Google `HttpError` and network errors in a `SheetError` with a safe message. Map 403/404 from Google to a 400 at creation and to 502 at request time. Map timeouts to 504.
- Never include raw Google error bodies, tokens or the service account JSON in responses or logs.

### 7.2 Writing

Writes always use the Sheets API with the service account, for both public and private sheets. The service account must have Editor access.

- POST uses `values.append` with `valueInputOption=USER_ENTERED` and `insertDataOption=INSERT_ROWS`.
- PUT uses `values.update` on `{tab}!A{row_id}`, after reading the current row to merge unchanged cells.
- DELETE uses `batchUpdate` with `deleteDimension`. Resolve the numeric `sheetId` from the tab name at call time.
- If the service account lacks Editor access, return 502 with a message telling the owner to grant it (without exposing internals).

**Security note:** `USER_ENTERED` lets cell values starting with `=` be interpreted as formulas. Decision for v1: use `RAW` instead of `USER_ENTERED` so API-supplied values are never executed as formulas. Document this in the API docs.

### 7.3 Caching

- Cache key: `sheets:{endpoint_id}:rows`. Value: the parsed row list.
- TTL: setting `SHEETS_CACHE_TTL`, default 30 seconds.
- Only GET reads use the cache. Invalidate on every successful write, on endpoint update (FR-8) and on delete.
- **Multi-worker caveat:** production runs multiple gunicorn workers. If the cache is `LocMemCache`, invalidation in one worker will not reach the others. Use `DatabaseCache` (run `createcachetable`) or another shared backend, or document that staleness up to the TTL is expected. Confirm via V4.
- Cache stampede protection: when the cache is empty and many requests arrive, only one should call Google. A simple approach is a short-lived lock via `cache.add(lock_key, 1, timeout=10)`; others wait briefly or retry once, then fall back to a direct read.

### 7.4 Write serialisation

Two concurrent writes to the same spreadsheet can corrupt row targeting (especially after deletes). Serialise writes per `spreadsheet_id` using a lock. With a shared cache, `cache.add` with a timeout works for v1. Document that a lock timeout returns 409 with a retry hint.

### 7.5 Row identity (known limitation)

`_id` is the sheet row number. After a DELETE, every row below shifts up by one, so previously returned `_id` values may point at different rows. This is accepted for v1 and must be stated in the API documentation. Do not invent a hidden id column in v1.

## 8. Security requirements

| ID | Requirement |
| --- | --- |
| SR-1 | Every view declares `authentication_classes` and `permission_classes` explicitly. |
| SR-2 | Ownership is enforced on every management query (filter by app, and app by developer). |
| SR-3 | Key comparison must be constant-time if any raw key comparison is introduced. Prefer relying on `ApiKeyAuthentication`. |
| SR-4 | A key from app A must never read or write app B’s endpoints (403). |
| SR-5 | The service account credentials are read only from the environment, never stored in the database, never logged and never returned by any endpoint. Only the email is exposed (FR-10). |
| SR-6 | Input size limits: request body max 100 KB; max 200 columns; cell values max 50,000 characters (Google’s limit). Exceeding returns 413 or 400 as appropriate. |
| SR-7 | All output is JSON. The consumer is responsible for escaping when rendering. Do not attempt HTML sanitisation in the API. |
| SR-8 | CORS for the data API: allow GET from any origin for public endpoints, since browsers will call them. Writes and keyed reads are server-to-server, so they should not be enabled for browser origins. Follow the project’s existing CORS configuration and confirm the approach in the PR. |
| SR-9 | Anonymous reads expose the sheet to anyone with the slug. The management API response and docs must state this plainly. |
| SR-10 | Slugs are not secret. Do not rely on slug obscurity for access control. |

## 9. Rate limiting

- Apply a DRF throttle to `SheetDataView`.
- Anonymous reads: default `120/min` per IP, configurable via `SHEETS_ANON_RATE`.
- Keyed requests: default `600/min` per key, configurable via `SHEETS_KEY_RATE`.
- Add a per-endpoint throttle for writes: default `30/min`, configurable via `SHEETS_WRITE_RATE`, to protect Google quotas.
- Exceeded limits return 429 with `Retry-After`.
- If Google returns 429, surface 503 with `Retry-After` and do not retry in a tight loop.

## 10. Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-1 | Cached GET responds in under 100 ms server time at p95. |
| NFR-2 | Uncached GET is bounded by one Google call plus parsing. A hard timeout of 10 seconds applies to all outbound calls. |
| NFR-3 | Support sheets up to 10,000 rows and 50 columns. Larger sheets may return 413 at creation. |
| NFR-4 | No Redis dependency. The app must work with the project’s existing SQLite/Postgres + Django-Q2 setup. |
| NFR-5 | Code follows the existing style; type hints on service functions; docstrings on public functions. |
| NFR-6 | Structured logging for outbound Google errors (endpoint id, status, operation), with no secrets. |
| NFR-7 | Migrations are reversible and non-destructive. |

## 11. Configuration

| Variable / setting | Default | Purpose |
| --- | --- | --- |
| `GOOGLE_SERVICE_ACCOUNT_JSON` / `GOOGLE_SERVICE_ACCOUNT_FILE` | (existing) | Service account credentials |
| `SHEETS_CACHE_TTL` | 30 | Seconds to cache rows |
| `SHEETS_ANON_RATE` | `120/min` | Anonymous read throttle |
| `SHEETS_KEY_RATE` | `600/min` | Keyed request throttle |
| `SHEETS_WRITE_RATE` | `30/min` | Per-endpoint write throttle |
| `SHEETS_MAX_LIMIT` | 1000 | Maximum `limit` |
| `SHEETS_HTTP_TIMEOUT` | 10 | Seconds for outbound calls |

Add the new settings to the README configuration table.

## 12. Error handling summary

| Condition | Status |
| --- | --- |
| Endpoint not found or inactive | 404 |
| Method not enabled on endpoint | 405 |
| Missing or invalid key where required | 401 |
| Valid key, wrong app | 403 |
| Invalid body, unknown column, bad pagination | 400 |
| Row not found | 404 |
| Body or sheet too large | 413 |
| Write lock timeout | 409 |
| Throttled | 429 |
| Google unreachable or permission error at request time | 502 |
| Google timeout | 504 |
| Google quota exhausted | 503 |

## 13. Integration steps

1. Add `google-api-python-client`, `google-auth` and `requests` to `requirements.txt`.
2. Add `"sheets"` to `INSTALLED_APPS`.
3. In the project `urls.py`, mount `path("api/sheets/", include("sheets.urls"))` and `path("auth/apps/<int:app_id>/sheets/", include("sheets.management_urls"))`.
4. Make sure the mount order does not collide with existing `/auth/apps/{id}/...` routes.
5. Configure the shared cache and run `createcachetable` if using `DatabaseCache`.
6. Run `makemigrations sheets` and `migrate`.
7. Enable the Google Sheets API on the service account’s Google Cloud project.
8. Add the new settings to the README and `DOCUMENTATION.md`, including the API reference for all new endpoints.
9. Update the root `GET /` service description to list the new endpoints.

## 14. Testing requirements

Tests live in `sheets/tests.py` (or a `tests/` package) and must mock `sheets_manager` so they never call Google. Cover at least:

**Management**

- Create succeeds for a valid public sheet and a valid private sheet (mocked).
- Create fails with 400 for a bad URL, an inaccessible sheet (message includes service account email), and duplicate or blank headers.
- Slug collisions produce `-2`, `-3`.
- A developer cannot list, read, patch or delete another developer’s endpoints (404).
- PATCH toggles each `allow_*` flag; immutable fields are rejected or ignored.
- DELETE removes the endpoint and clears the cache.
- The service account email endpoint returns the email only.

**Data plane**

- GET without a key works when `read_requires_key=False`; returns 401 when True.
- Each of POST, PUT and DELETE returns 405 when its flag is off, 401 without a key, 403 with another app’s key, and succeeds with the owner’s key.
- Order of checks: 404 before 405 before 401/403 before 400.
- Pagination bounds, filtering, unknown column 400, single row fetch and 404.
- POST rejects unknown keys; PUT is partial; header row is protected (`row_id` 1 returns 400).
- Cache hit avoids a Google call; every write invalidates the cache.
- Revoked API key returns 401.
- Google errors map to the statuses in section 12.
- Throttling returns 429.

Optionally, one manual end-to-end test against a real test spreadsheet before release.

## 15. Acceptance criteria

The work is done when all of these hold:

1. A developer can create an endpoint for a public sheet and a private sheet (shared with the service account) and receives a working endpoint URL.
2. Method configuration via PATCH takes effect immediately and is enforced by the data API.
3. Anonymous GET works by default; POST/PUT/DELETE only work with the owning app’s `ffk_` key and only when enabled.
4. Cross-tenant access is impossible in both APIs.
5. All tests in section 14 pass, and the existing test suite still passes.
6. No secrets appear in responses or logs.
7. README and `DOCUMENTATION.md` document the new endpoints, settings and the known limitations.
8. The verification items V1 to V7 are answered in the PR description.

## 16. Known limitations to document

- `_id` is the sheet row number and shifts after a delete.
- All values are strings; no type inference.
- Public sheet reads depend on Google’s CSV export behaviour and may be rate limited by Google.
- Heavy write traffic is limited by Google’s Sheets API quotas.
- Anonymous read means anyone with the endpoint URL can read the sheet’s contents.

## 17. Suggested delivery phases

| Phase | Deliverable |
| --- | --- |
| 1 | Models, migration, `sheets_manager` read path (public and private), manual shell test |
| 2 | Management API (create, list, patch, delete, service-account email) with tests |
| 3 | Data API GET with cache, pagination, filtering, throttling, with tests |
| 4 | POST, PUT and DELETE with write lock, cache invalidation, error mapping, with tests |
| 5 | Documentation, settings table, final review against the acceptance criteria |

## 18. Risks

| Risk | Mitigation |
| --- | --- |
| Google quota exhaustion | Cache, per-endpoint write throttle, 503 with `Retry-After` |
| Stale cache across workers | Shared cache backend (V4) |
| Row id drift after deletes | Documented limitation; designated key column in a later version |
| Formula injection via writes | Use `RAW` value input option |
| Misread auth classes in FileForge | Verification items V1 to V3 done first, behind a single helper that resolves the calling app |

"""Django settings for FileForge."""
from __future__ import annotations

import os
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(os.path.join(BASE_DIR, '.env'))

_INSECURE_KEY = "django-insecure-dev-only-key-do-not-use-in-production"

SECRET_KEY = os.environ.get("SECRET_KEY", _INSECURE_KEY)

DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"

if not DEBUG and SECRET_KEY == _INSECURE_KEY:
    raise RuntimeError(
        "SECURITY ERROR: SECRET_KEY has not been set. "
        "Set the SECRET_KEY environment variable before running in production."
    )

# Detect if running on PythonAnywhere
ON_PYTHONANYWHERE = True

if not DEBUG:
    ALLOWED_HOSTS = ['fileforge1.pythonanywhere.com', 'www.fileforge1.pythonanywhere.com']
else:
    ALLOWED_HOSTS = ['localhost', '127.0.0.1', '*']

CSRF_TRUSTED_ORIGINS = [
    'https://fileforge1.pythonanywhere.com',
    "https://fileforgeservice.web.app",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5000",
    "http://127.0.0.1:5000"
    "https://*.replit.dev",
    "https://*.replit.app",
    "https://*.repl.co",
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_q",
    "fileforge_auth",
    "storage",
    "sheets",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "fileforge.urls"

# ---------------------------------------------------------------------------
# Custom user model
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "fileforge_auth.DeveloperUser"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "fileforge.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static & media files
# ---------------------------------------------------------------------------
STATIC_URL = '/static/'
STATICFILES_STORAGE = 'django.contrib.staticfiles.storage.StaticFilesStorage'

if ON_PYTHONANYWHERE:
    STATIC_ROOT = os.path.join(BASE_DIR, 'static')
else:
    STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = []

MEDIA_URL = '/media/'
DEFAULT_FILE_STORAGE = 'django.core.files.storage.FileSystemStorage'

if ON_PYTHONANYWHERE:
    MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
else:
    MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": [
        "fileforge_auth.permissions.IsAuthenticatedApp",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "fileforge_auth.authentication.ApiKeyAuthentication",
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
}

# ---------------------------------------------------------------------------
# SimpleJWT
# ---------------------------------------------------------------------------
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(
        minutes=int(os.environ.get("JWT_ACCESS_MINUTES", 30))
    ),
    "REFRESH_TOKEN_LIFETIME": timedelta(
        days=int(os.environ.get("JWT_REFRESH_DAYS", 7))
    ),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "ALGORITHM": "HS256",
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "user_id",
    "AUTH_TOKEN_CLASSES": ("rest_framework_simplejwt.tokens.AccessToken",),
    "TOKEN_OBTAIN_SERIALIZER": "fileforge_auth.token_serializers.EmailTokenObtainPairSerializer",
}

# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------
if DEBUG:
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOWED_ORIGINS = [
        'https://fileforge1.pythonanywhere.com',
        "https://fileforgeservice.web.app",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5000",
        "http://127.0.0.1:5000",
    ]
CORS_ALLOW_CREDENTIALS = True

# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "fileforge_cache",
    },
}

# ---------------------------------------------------------------------------
# FileForge configuration
# ---------------------------------------------------------------------------
FILEFORGE_TEMP_DIR = Path(
    os.environ.get("FILEFORGE_TEMP_DIR", BASE_DIR / "tmp_uploads")
)
# Directory is created in storage.apps.StorageConfig.ready() — not here.

FILEFORGE_MAX_UPLOAD_SIZE = int(
    os.environ.get("FILEFORGE_MAX_UPLOAD_SIZE", 100 * 1024 * 1024)  # 100MB
)

FILEFORGE_DEFAULT_MAX_SYNC_SIZE = int(
    os.environ.get("FILEFORGE_DEFAULT_MAX_SYNC_SIZE", 5 * 1024 * 1024)  #   5MB
)

FILEFORGE_PROVIDER_MAX_SYNC_SIZE = {
    "google_drive": int(
        os.environ.get("FILEFORGE_GOOGLE_DRIVE_MAX_SYNC_SIZE", 5 * 1024 * 1024)
    ),
    "cloudinary": int(
        os.environ.get("FILEFORGE_CLOUDINARY_MAX_SYNC_SIZE", 10 * 1024 * 1024)
    ),
}

# ---------------------------------------------------------------------------
# Provider credentials
#
# These are the FileForge operator's own env-level defaults, merged with
# per-owner StorageCredential rows at request time. Per-owner credentials
# always win over these defaults.
#
# Cloudinary: the provider builds its own urllib3 ProxyManager per-instance
# so api_proxy is just another credential key — no SDK globals are touched.
#
# PythonAnywhere free accounts require outbound HTTP to go through their
# proxy. Set CLOUDINARY_API_PROXY to http://proxy.server:3128 (or leave it
# unset on paid accounts / other hosts where direct connections are allowed).
# ---------------------------------------------------------------------------
FILEFORGE_PROVIDER_ENV_CREDENTIALS = {
    "google_drive": {
        # --- Service account auth (Workspace / shared drives) ---
        "service_account_json": os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"),
        "service_account_file": os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE"),
        # --- OAuth2 refresh-token auth (personal Drive accounts) ---
        # Generate with: python generate_google_token.py
        "oauth2_client_id": os.environ.get("GOOGLE_CLIENT_ID"),
        "oauth2_client_secret": os.environ.get("GOOGLE_CLIENT_SECRET"),
        "oauth2_refresh_token": os.environ.get("GOOGLE_REFRESH_TOKEN"),
        # --- Shared ---
        "folder_id": os.environ.get("GOOGLE_DRIVE_FOLDER_ID"),
    },
    "cloudinary": {
        "cloud_name": os.environ.get("CLOUDINARY_CLOUD_NAME"),
        "api_key": os.environ.get("CLOUDINARY_API_KEY"),
        "api_secret": os.environ.get("CLOUDINARY_API_SECRET"),
        "url": os.environ.get("CLOUDINARY_URL"),
        "api_proxy": os.environ.get(
            "CLOUDINARY_API_PROXY",
            "http://proxy.server:3128" if ON_PYTHONANYWHERE else "",
        ),
    },
}

# ---------------------------------------------------------------------------
# Google Sheets API
# ---------------------------------------------------------------------------
SHEETS_CACHE_TTL = int(os.environ.get("SHEETS_CACHE_TTL", 30))
SHEETS_ANON_RATE = os.environ.get("SHEETS_ANON_RATE", "120/min")
SHEETS_KEY_RATE = os.environ.get("SHEETS_KEY_RATE", "600/min")
SHEETS_WRITE_RATE = os.environ.get("SHEETS_WRITE_RATE", "30/min")
SHEETS_MAX_LIMIT = int(os.environ.get("SHEETS_MAX_LIMIT", 1000))
SHEETS_HTTP_TIMEOUT = int(os.environ.get("SHEETS_HTTP_TIMEOUT", 10))

# Kept for backward-compat — new code reads owner from request.auth.app.owner_slug
FILEFORGE_OWNER_HEADER = "X-App-Owner"
FILEFORGE_DEFAULT_OWNER = os.environ.get("FILEFORGE_DEFAULT_OWNER", "default")

Q_CLUSTER = {
    "name": "fileforge",
    "workers": int(os.environ.get("FILEFORGE_Q_WORKERS", 2)),
    "timeout": 600,
    "retry": 660,
    "queue_limit": 50,
    "bulk": 1,
    "orm": "default",
    "sync": os.environ.get("FILEFORGE_Q_SYNC", "0") == "1",
    "save_limit": 250,
    "catch_up": False,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "fileforge": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "storage": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "fileforge_auth": {"handlers": ["console"], "level": "INFO", "propagate": False},
    },
}
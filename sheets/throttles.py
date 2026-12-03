from django.conf import settings
from rest_framework.throttling import SimpleRateThrottle


class SheetsAnonThrottle(SimpleRateThrottle):
    scope = "sheets_anon"

    def get_cache_key(self, request, view):
        if request.auth is not None:
            return None
        ident = self.get_ident(request)
        return self.cache_format % {
            "scope": self.scope,
            "ident": ident,
        }

    def get_rate(self):
        return getattr(settings, "SHEETS_ANON_RATE", "120/min")


class SheetsKeyThrottle(SimpleRateThrottle):
    scope = "sheets_key"

    def get_cache_key(self, request, view):
        if request.auth is None:
            return None
        ident = getattr(request.auth, "key_hash", None)
        if not ident:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": ident,
        }

    def get_rate(self):
        return getattr(settings, "SHEETS_KEY_RATE", "600/min")


class SheetsWriteThrottle(SimpleRateThrottle):
    scope = "sheets_write"

    def get_cache_key(self, request, view):
        if request.method == "GET":
            return None
        endpoint = getattr(view, "endpoint", None)
        if endpoint is None:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": endpoint.pk,
        }

    def get_rate(self):
        return getattr(settings, "SHEETS_WRITE_RATE", "30/min")

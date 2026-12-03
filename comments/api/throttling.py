"""DRF rate-limiting throttle classes matching Remark42 route groups."""

from __future__ import annotations

from django.conf import settings
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle


class _Remark42Throttle(SimpleRateThrottle):
    """Base IP-keyed throttle enabled when PYREMARK42_ENABLE_THROTTLING=True."""

    def get_rate(self):
        rates = api_settings.DEFAULT_THROTTLE_RATES or {}
        return rates.get(self.scope)

    def allow_request(self, request, view):
        if not getattr(settings, "PYREMARK42_ENABLE_THROTTLING", False):
            return True
        return super().allow_request(request, view)

    def get_cache_key(self, request, view):
        ident = self.get_ident(request)
        return self.cache_format % {"scope": self.scope, "ident": ident}


class OpenRouteThrottle(_Remark42Throttle):
    scope = "remark42_open"


class UpdateRouteThrottle(_Remark42Throttle):
    scope = "remark42_update"


class AuthRouteThrottle(_Remark42Throttle):
    scope = "remark42_auth"


class AdminRouteThrottle(_Remark42Throttle):
    scope = "remark42_admin"

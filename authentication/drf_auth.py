"""DRF Authentication backend implementing Remark42's JWT + XSRF token contract."""

from __future__ import annotations

import base64
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from authentication.tokens import (
    EMBEDDED_JWT_COOKIE,
    JWT_COOKIE_NAME,
    JWT_HEADER_NAME,
    XSRF_HEADER_NAME,
    Remark42User,
    encode_id,
    is_embedded_request,
    parse_auth_token,
)

User = get_user_model()
_MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class Remark42JWTAuthentication(BaseAuthentication):
    """Authenticate requests via Remark42 X-JWT header or JWT/embedded cookie + XSRF."""

    def authenticate(self, request):
        header_token = request.META.get(JWT_HEADER_NAME, "").strip()
        from_cookie = False
        token_str = ""

        if header_token:
            token_str = header_token
        elif is_embedded_request(request) and EMBEDDED_JWT_COOKIE in request.COOKIES:
            token_str = request.COOKIES.get(EMBEDDED_JWT_COOKIE, "")
            from_cookie = True
        elif JWT_COOKIE_NAME in request.COOKIES:
            token_str = request.COOKIES.get(JWT_COOKIE_NAME, "")
            from_cookie = True

        if not token_str:
            return None

        claims = parse_auth_token(token_str)
        if (
            not claims
            or claims.get("purpose")
            or claims.get("delete_me")
            or not isinstance(claims.get("user"), dict)
        ):
            raise AuthenticationFailed("Invalid or expired authentication token")

        # Cookie-based auth requires matching X-XSRF-TOKEN header on mutating requests
        if from_cookie and request.method in _MUTATING_METHODS:
            expected_xsrf = claims.get("jti", "")
            provided_xsrf = request.META.get(XSRF_HEADER_NAME, "").strip()
            if expected_xsrf and provided_xsrf != expected_xsrf:
                raise AuthenticationFailed("XSRF token mismatch")

        user_data = claims["user"]
        django_user = None
        django_uid = claims.get("django_uid")
        if django_uid is not None:
            django_user = User.objects.filter(pk=django_uid, is_active=True).first()

        principal = Remark42User(
            id=user_data.get("id", ""),
            name=user_data.get("name", ""),
            picture=user_data.get("picture", ""),
            admin=bool(user_data.get("admin", False))
            or bool(django_user and (django_user.is_staff or django_user.is_superuser)),
            site_id=user_data.get("site_id", ""),
            email=user_data.get("email", "") or (django_user.email if django_user else ""),
            django_user=django_user,
        )
        return (principal, claims)


class Remark42AdminBasicAuthentication(BaseAuthentication):
    """HTTP Basic Auth for admin:<PYREMARK42_ADMIN_PASSWD> (matching Remark42 ADMIN_PASSWD)."""

    def authenticate_header(self, request):
        return 'Basic realm="pyremark42"'

    def authenticate(self, request):
        configured = getattr(settings, "PYREMARK42_ADMIN_PASSWD", "")
        if not configured:
            return None

        auth_header = request.META.get("HTTP_AUTHORIZATION", "")
        if not auth_header.lower().startswith("basic "):
            return None

        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
            username, password = decoded.split(":", 1)
        except Exception:
            return None

        if not (
            secrets.compare_digest(username, "admin")
            and secrets.compare_digest(password, configured)
        ):
            return None

        principal = Remark42User(
            id="admin",
            name="admin",
            admin=True,
            site_id=request.GET.get("site", ""),
        )
        return (principal, {"basic_admin": True})


def get_remark42_user(request, site_id: str = "") -> Remark42User | None:
    """Normalize request.user (Remark42User or Django User) into Remark42User or None."""
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    if isinstance(user, Remark42User):
        return user
    # Django User (via SessionAuthentication / admin / test force_authenticate)
    name = user.get_full_name() or user.username
    if user.is_superuser or user.is_staff:
        uid = f"admin_{user.pk}"
    elif user.email:
        uid = f"email_{encode_id(user.email.lower())}"
    else:
        uid = f"user_{user.pk}"
    return Remark42User(
        id=uid,
        name=name,
        picture="",
        admin=bool(user.is_staff or user.is_superuser),
        site_id=site_id,
        email=getattr(user, "email", "") or "",
        django_user=user,
    )

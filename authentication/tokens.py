"""Remark42-compatible JWT, XSRF cookie, username, and email token utilities."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass
from email.utils import parseaddr

import jwt
from django.conf import settings
from django.core.cache import cache

JWT_COOKIE_NAME = "JWT"
XSRF_COOKIE_NAME = "XSRF-TOKEN"
EMBEDDED_JWT_COOKIE = "__Host-JWT-EMBEDDED"
EMBEDDED_XSRF_COOKIE = "__Host-XSRF-TOKEN-EMBEDDED"
JWT_HEADER_NAME = "HTTP_X_JWT"
XSRF_HEADER_NAME = "HTTP_X_XSRF_TOKEN"
PARTITIONED_HEADER_NAME = "HTTP_X_REMARK42_PARTITIONED_COOKIE"

EMAIL_TOKEN_TTL = 30 * 60  # 30 minutes
_USED_TOKEN_PREFIX = "pyremark42:used_email_tkn:"
_USERNAME_ALLOWED_PUNCT = {"_", ".", "-", " "}
_PLAIN_EMAIL_RE = re.compile(r"^[^@\s?#]+@[^@\s?#]+\.[^@\s?#]+$")


@dataclass
class Remark42User:
    """Authenticated Remark42 user principal."""

    id: str
    name: str
    picture: str = ""
    admin: bool = False
    site_id: str = ""
    email: str = ""
    django_user: object | None = None

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    @property
    def is_anon_provider(self) -> bool:
        return self.id.startswith("anonymous_")

    @property
    def is_staff(self) -> bool:
        return self.admin

    def to_dict(
        self,
        *,
        verified: bool = False,
        blocked: bool = False,
        email_subscription: bool = False,
        include_ip: str = "",
    ) -> dict:
        data: dict = {
            "name": self.name,
            "id": self.id,
            "picture": self.picture,
            "admin": self.admin,
        }
        if include_ip:
            data["ip"] = include_ip
        if blocked:
            data["block"] = True
        if verified:
            data["verified"] = True
        if email_subscription:
            data["email_subscription"] = True
        if self.site_id:
            data["site_id"] = self.site_id
        return data


_SHA1_HEX_RE = re.compile(r"^[0-9a-f]{40}$")


def encode_id(val: str) -> str:
    """SHA-1 hex digest matching Remark42 store.EncodeID (idempotent on SHA-1 hex)."""
    if _SHA1_HEX_RE.match(val):
        return val
    return hashlib.sha1(val.encode("utf-8")).hexdigest()


def check_username(name: str, *, allow_dots: bool = True) -> str | None:
    """Validate username per Remark42 store.CheckUserName.

    Returns an error message string if invalid, or None if valid.
    """
    if not name or name.startswith(" ") or name.endswith(" "):
        return "name starts or ends with a space"
    if not (3 <= len(name) <= 64):
        return "name should be 3 to 64 characters long"
    for ch in name:
        if ch in _USERNAME_ALLOWED_PUNCT:
            if ch == "." and not allow_dots:
                return "name should not contain dots"
            continue
        if ch.isascii() and ch.isdigit():
            continue
        if unicodedata.category(ch).startswith("L"):
            continue
        return "name should have letters, digits, underscores, dots, hyphens and spaces only"
    return None


def is_plain_email(address: str) -> bool:
    """Return True if address is a plain email address with no display name or control chars."""
    if not address or any(not ch.isprintable() for ch in address):
        return False
    realname, parsed = parseaddr(address)
    if realname or parsed != address:
        return False
    return bool(_PLAIN_EMAIL_RE.match(address))


def get_client_ip(request) -> str:
    """Extract client IP address from Django request."""
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    x_real_ip = request.META.get("HTTP_X_REAL_IP")
    if x_real_ip:
        return x_real_ip.strip()
    return request.META.get("REMOTE_ADDR", "")


def _jwt_secret() -> str:
    return getattr(settings, "PYREMARK42_JWT_SECRET", None) or settings.SECRET_KEY


def issue_auth_tokens(user: Remark42User, ttl: int | None = None) -> tuple[str, str]:
    """Create a signed JWT and matching XSRF token (jti) for a Remark42User."""
    now = int(time.time())
    lifetime = ttl if ttl is not None else getattr(settings, "PYREMARK42_JWT_TTL", 60 * 60 * 24 * 7)
    xsrf = secrets.token_urlsafe(24)

    payload: dict = {
        "iss": "pyremark42",
        "iat": now,
        "exp": now + lifetime,
        "jti": xsrf,
        "aud": [user.site_id] if user.site_id else [],
        "user": {
            "id": user.id,
            "name": user.name,
            "picture": user.picture,
            "admin": user.admin,
            "site_id": user.site_id,
            "email": user.email,
        },
    }
    if user.django_user is not None and getattr(user.django_user, "pk", None) is not None:
        payload["django_uid"] = user.django_user.pk

    token_str = jwt.encode(payload, _jwt_secret(), algorithm="HS256")
    return token_str, xsrf


def parse_auth_token(token_str: str) -> dict | None:
    """Decode and verify a Remark42 session JWT. Returns claims dict or None."""
    if not token_str:
        return None
    try:
        return jwt.decode(
            token_str,
            _jwt_secret(),
            algorithms=["HS256"],
            options={"verify_aud": False},
        )
    except jwt.PyJWTError:
        return None


def is_embedded_request(request) -> bool:
    """Return True when the client asks for partitioned embedded cookies over HTTPS."""
    return (
        request is not None
        and request.META.get(PARTITIONED_HEADER_NAME) == "1"
        and request.is_secure()
    )


def set_auth_cookies(
    response,
    jwt_token: str,
    xsrf_token: str,
    *,
    request=None,
    ttl: int | None = None,
    embedded: bool | None = None,
):
    """Attach Remark42 JWT + XSRF-TOKEN cookies (and optional X-JWT header) to response."""
    max_age = ttl if ttl is not None else getattr(settings, "PYREMARK42_JWT_TTL", 60 * 60 * 24 * 7)
    is_https = bool(request and request.is_secure())
    use_embedded = is_embedded_request(request) if embedded is None else embedded

    if use_embedded and is_https:
        response.set_cookie(
            EMBEDDED_JWT_COOKIE,
            jwt_token,
            max_age=max_age,
            httponly=True,
            secure=True,
            samesite="None",
            path="/",
        )
        response.set_cookie(
            EMBEDDED_XSRF_COOKIE,
            xsrf_token,
            max_age=max_age,
            httponly=False,
            secure=True,
            samesite="None",
            path="/",
        )
    else:
        response.set_cookie(
            JWT_COOKIE_NAME,
            jwt_token,
            max_age=max_age,
            httponly=True,
            secure=is_https,
            samesite="Lax",
            path="/",
        )
        response.set_cookie(
            XSRF_COOKIE_NAME,
            xsrf_token,
            max_age=max_age,
            httponly=False,
            secure=is_https,
            samesite="Lax",
            path="/",
        )

    if getattr(settings, "PYREMARK42_SEND_JWT_HEADER", False) and not use_embedded:
        response["X-JWT"] = jwt_token

    return response


def clear_auth_cookies(response):
    """Expire all Remark42 auth cookies."""
    for name in (JWT_COOKIE_NAME, XSRF_COOKIE_NAME, EMBEDDED_JWT_COOKIE, EMBEDDED_XSRF_COOKIE):
        response.delete_cookie(name, path="/")
    return response


def make_email_login_token(
    email: str,
    username: str,
    site_id: str,
    *,
    ttl: int = EMAIL_TOKEN_TTL,
) -> str:
    """Create a short-lived signed token for Remark42 two-step email login."""
    now = int(time.time())
    jti = secrets.token_urlsafe(16)
    payload = {
        "iss": "pyremark42",
        "purpose": "email_login",
        "iat": now,
        "exp": now + ttl,
        "jti": jti,
        "email": email,
        "user": username,
        "site": site_id,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def consume_email_login_token(token_str: str) -> dict | None:
    """Verify and consume a one-time email login token. Returns payload or None."""
    claims = parse_auth_token(token_str)
    if not claims or claims.get("purpose") != "email_login":
        return None
    jti = claims.get("jti")
    if not jti:
        return None
    cache_key = f"{_USED_TOKEN_PREFIX}{jti}"
    if cache.get(cache_key):
        return None
    remaining = max(60, int(claims.get("exp", 0) - time.time()))
    cache.set(cache_key, True, timeout=remaining)
    return claims


def make_email_subscribe_token(
    user_id: str,
    email: str,
    site_id: str,
    *,
    ttl: int = EMAIL_TOKEN_TTL,
) -> str:
    """Create a signed token for email notification subscription confirmation."""
    now = int(time.time())
    payload = {
        "iss": "pyremark42",
        "purpose": "email_subscribe",
        "iat": now,
        "exp": now + ttl,
        "user_id": user_id,
        "email": email,
        "site": site_id,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def parse_email_subscribe_token(token_str: str) -> dict | None:
    """Verify an email subscription confirmation token."""
    claims = parse_auth_token(token_str)
    if not claims or claims.get("purpose") != "email_subscribe":
        return None
    return claims


def make_unsubscribe_token(
    user_id: str,
    email: str,
    site_id: str,
    *,
    ttl: int = 60 * 60 * 24 * 365 * 10,
) -> str:
    """Create a long-lived signed token for one-click email unsubscribe links."""
    now = int(time.time())
    payload = {
        "iss": "pyremark42",
        "purpose": "email_unsubscribe",
        "iat": now,
        "exp": now + ttl,
        "user_id": user_id,
        "email": email,
        "site": site_id,
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def parse_unsubscribe_token(token_str: str) -> dict | None:
    """Verify an email unsubscribe token."""
    claims = parse_auth_token(token_str)
    if not claims or claims.get("purpose") != "email_unsubscribe":
        return None
    return claims


def make_deleteme_token(
    user: Remark42User,
    site_id: str,
    *,
    ttl: int = 60 * 60 * 24 * 90,
) -> str:
    """Create a 90-day GDPR delete_me request token (never usable as a login JWT)."""
    now = int(time.time())
    payload = {
        "iss": "pyremark42",
        "purpose": "delete_me",
        "iat": now,
        "exp": now + ttl,
        "aud": [site_id],
        "delete_me": True,
        "user": {
            "id": user.id,
            "name": user.name,
            "picture": user.picture,
        },
    }
    return jwt.encode(payload, _jwt_secret(), algorithm="HS256")


def parse_deleteme_token(token_str: str) -> dict | None:
    """Verify a GDPR delete_me token."""
    claims = parse_auth_token(token_str)
    if (
        not claims
        or claims.get("purpose") != "delete_me"
        or not claims.get("delete_me")
        or not isinstance(claims.get("user"), dict)
    ):
        return None
    return claims

"""Remark42-compatible authentication views mounted at /auth/."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from urllib.parse import quote, urlencode, urlparse

from allauth.socialaccount.providers import registry as allauth_registry
from django.conf import settings
from django.contrib.auth import get_user_model, logout
from django.core.cache import cache
from django.core.mail import send_mail
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.drf_auth import get_remark42_user
from authentication.tokens import (
    Remark42User,
    check_username,
    clear_auth_cookies,
    consume_email_login_token,
    encode_id,
    get_client_ip,
    is_plain_email,
    issue_auth_tokens,
    make_email_login_token,
    set_auth_cookies,
)
from comments.services import errors
from sites_app.models import CommentSite

logger = logging.getLogger(__name__)
User = get_user_model()

# Remark42 provider aliases -> django-allauth provider IDs (any installed allauth provider works)
_PROVIDER_ALIASES = {
    "twitter": "twitter_oauth2",
}
_HANDOFF_PREFIX = "pyremark42:handoff:"
_HANDOFF_TTL = 600


def _resolve_allauth_provider(provider: str) -> str | None:
    """Resolve a Remark42 provider name dynamically against django-allauth's provider registry."""
    if not provider:
        return None
    name = provider.strip().lower()
    registered_ids = {cls.id for cls in allauth_registry.get_class_list()}
    alias = _PROVIDER_ALIASES.get(name)
    if alias and alias in registered_ids:
        return alias
    if name in registered_ids:
        return name
    return None


def _handoff_binding_cookie_name(txn: str, *, is_https: bool) -> str:
    tag = hashlib.sha256(txn.encode("ascii")).hexdigest()[:12]
    prefix = "__Host-remark42-handoff-" if is_https else "remark42_handoff_"
    return f"{prefix}{tag}"


_DEFAULT_OAUTH_REDIRECT = "/web/iframe.html?selfClose"


def _safe_from_url(from_url: str, site_id: str, request) -> str:
    """Validate an OAuth/handoff post-login redirect target against open redirects."""
    candidate = (from_url or "").strip()
    if not candidate:
        return _DEFAULT_OAUTH_REDIRECT
    # Relative paths (must start with single '/' and not '//' or '/\\')
    if (
        candidate.startswith("/")
        and not candidate.startswith("//")
        and not candidate.startswith("/\\")
    ):
        return candidate
    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return _DEFAULT_OAUTH_REDIRECT
    host = parsed.hostname or ""
    req_host = (request.get_host().split(":", 1)[0] if request else "").lower()
    configured_host = (urlparse(getattr(settings, "PYREMARK42_URL", "")).hostname or "").lower()
    if host.lower() in {h for h in (req_host, configured_host) if h}:
        return candidate
    if site_id:
        site = CommentSite.resolve(site_id)
        if site and site.is_domain_allowed(candidate):
            return candidate
    return _DEFAULT_OAUTH_REDIRECT


class AuthStatusView(APIView):
    """GET /auth/status — always 200 OK, reports whether the caller is signed in."""

    permission_classes = [AllowAny]

    def get(self, request):
        site_id = request.GET.get("site", "")
        user = get_remark42_user(request, site_id=site_id)
        if user is not None:
            return Response({"status": "logged in", "user": user.name})
        return Response({"status": "not logged in"})


class AuthListView(APIView):
    """GET /auth/list — returns list of enabled auth providers."""

    permission_classes = [AllowAny]

    def get(self, request):
        site_id = request.GET.get("site", "")
        site = (
            CommentSite.resolve(site_id)
            if site_id
            else CommentSite.objects.filter(is_active=True).first()
        )
        if site:
            return Response(site.get_auth_providers())
        return Response(["email", "anonymous"])


class AuthUserView(APIView):
    """GET /auth/user — returns authenticated auth-layer user info or 401."""

    permission_classes = [AllowAny]

    def get(self, request):
        site_id = request.GET.get("site", "")
        user = get_remark42_user(request, site_id=site_id)
        if user is None:
            return errors.error_response(
                status.HTTP_401_UNAUTHORIZED, "unauthorized", "not logged in", errors.ERR_NO_ACCESS
            )
        return Response(user.to_dict())


class AuthLogoutView(APIView):
    """GET/POST /auth/logout — expires Remark42 cookies and logs out Django session."""

    permission_classes = [AllowAny]

    def get(self, request):
        return self._logout(request)

    def post(self, request):
        return self._logout(request)

    def _logout(self, request):
        logout(request)
        resp = Response({"status": "logged out"})
        clear_auth_cookies(resp)
        return resp


class AnonymousLoginView(APIView):
    """GET /auth/anonymous/login?user=<name>&site=<site>&aud=<site> — Remark42 anonymous login."""

    permission_classes = [AllowAny]

    def get(self, request):
        site_id = request.GET.get("site") or request.GET.get("aud") or ""
        username = request.GET.get("user", "")

        site = CommentSite.resolve(site_id)
        if not site:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"site {site_id!r} not found",
                "invalid site",
                errors.ERR_SITE_NOT_FOUND,
            )
        if not site.anonymous_comments_enabled:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "anonymous login disabled",
                "anonymous login is not allowed for this site",
                errors.ERR_NO_ACCESS,
            )

        err_msg = check_username(username)
        if err_msg:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                err_msg,
                "invalid username",
                errors.ERR_NO_ACCESS,
            )

        # Deterministic anonymous ID scoped to username + site (matching Remark42)
        anon_seed = f"{username}::{site.effective_site_id}::{get_client_ip(request)}"
        anon_id = f"anonymous_{encode_id(anon_seed)}"
        principal = Remark42User(
            id=anon_id,
            name=username,
            picture="",
            admin=False,
            site_id=site.effective_site_id,
        )
        jwt_token, xsrf_token = issue_auth_tokens(principal)
        resp = Response(principal.to_dict())
        set_auth_cookies(resp, jwt_token, xsrf_token, request=request)
        return resp


class EmailLoginView(APIView):
    """GET /auth/email/login — Remark42 two-step email authentication.

    Step 1: GET /auth/email/login?address=<email>&user=<name>&site=<site>
            Sends verification token by email.
    Step 2: GET /auth/email/login?token=<jwt>&site=<site>
            Verifies one-time token and sets JWT + XSRF-TOKEN cookies.
    """

    permission_classes = [AllowAny]

    def get(self, request):
        token_param = request.GET.get("token", "").strip()
        if token_param:
            return self._verify_token(request, token_param)
        return self._initiate_login(request)

    def _initiate_login(self, request):
        address = request.GET.get("address", "").strip().lower()
        username = request.GET.get("user", "")
        site_id = request.GET.get("site", "")

        site = CommentSite.resolve(site_id)
        if not site:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"site {site_id!r} not found",
                "invalid site",
                errors.ERR_SITE_NOT_FOUND,
            )

        if not is_plain_email(address):
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "invalid email address",
                "address parameter must be a valid email address",
                errors.ERR_NO_ACCESS,
            )

        if username:
            # Remark42 validEmailAuth rejects dots in email login usernames
            err_msg = check_username(username, allow_dots=False)
            if err_msg:
                return errors.error_response(
                    status.HTTP_403_FORBIDDEN,
                    err_msg,
                    "invalid username",
                    errors.ERR_NO_ACCESS,
                )
        else:
            username = address.split("@")[0][:64]

        tkn = make_email_login_token(address, username, site.effective_site_id)
        base_url = getattr(settings, "PYREMARK42_URL", "").rstrip("/") or (
            f"{request.scheme}://{request.get_host()}"
        )
        login_link = f"{base_url}/email/login.html?tkn={tkn}"
        try:
            send_mail(
                subject=f"Sign in to {site.name}",
                message=(
                    f"Hi {username},\n\n"
                    f"Click this link to sign in:\n{login_link}\n\n"
                    f"Or paste this confirmation token into the comments form:\n\n"
                    f"{tkn}\n\n"
                    f"This token expires in 30 minutes."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[address],
                fail_silently=False,
            )
        except Exception:
            logger.exception("Failed to send email login token to %s", address)
            return errors.error_response(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                "failed to send confirmation email",
                "email delivery failed",
                errors.ERR_INTERNAL,
            )

        return Response({"user": username, "address": address})

    def _verify_token(self, request, token_param: str):
        claims = consume_email_login_token(token_param)
        if not claims:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "invalid or expired token",
                "sign-in token is invalid, expired, or already used",
                errors.ERR_NO_ACCESS,
            )

        address = claims["email"].lower()
        username = claims["user"]
        site_id = claims["site"]

        # Ensure a backing Django User exists (for admin visibility & django-allauth compatibility)
        django_user = User.objects.filter(email__iexact=address, is_active=True).first()
        if django_user is None:
            base = address.split("@")[0][:28] or "user"
            candidate = base
            idx = 1
            while User.objects.filter(username=candidate).exists():
                candidate = f"{base}{idx}"
                idx += 1
            django_user = User(
                username=candidate, email=address, first_name=username[:150], is_active=True
            )
            django_user.set_unusable_password()
            django_user.save()

        user_id = f"email_{encode_id(address)}"
        principal = Remark42User(
            id=user_id,
            name=username,
            picture="",
            admin=bool(django_user.is_staff or django_user.is_superuser),
            site_id=site_id,
            email=address,
            django_user=django_user,
        )
        jwt_token, xsrf_token = issue_auth_tokens(principal)
        resp = Response(principal.to_dict())
        set_auth_cookies(resp, jwt_token, xsrf_token, request=request)
        return resp


class OAuthLoginView(APIView):
    """GET /auth/<provider>/login?from=<url>&site=<site> — initiate social OAuth via allauth."""

    permission_classes = [AllowAny]

    def get(self, request, provider: str):
        allauth_provider = _resolve_allauth_provider(provider)
        if not allauth_provider:
            return errors.error_response(
                status.HTTP_404_NOT_FOUND,
                f"unknown provider {provider!r}",
                "provider not found",
                errors.ERR_NO_ACCESS,
            )

        try:
            login_url = reverse(f"{allauth_provider}_login")
        except NoReverseMatch:
            return errors.error_response(
                status.HTTP_404_NOT_FOUND,
                f"provider {provider!r} login route unavailable",
                "provider not found",
                errors.ERR_NO_ACCESS,
            )

        site_id = request.GET.get("site", "")
        from_url = _safe_from_url(
            request.GET.get("from", _DEFAULT_OAUTH_REDIRECT), site_id, request
        )
        handoff_txn = request.GET.get("txn", "")

        request.session["pyremark42_oauth_site"] = site_id
        request.session["pyremark42_oauth_from"] = from_url
        request.session["pyremark42_oauth_provider"] = provider
        if handoff_txn:
            request.session["pyremark42_oauth_txn"] = handoff_txn

        return redirect(login_url)


class OAuthCompleteView(APIView):
    """GET /auth/oauth/complete — allauth LOGIN_REDIRECT_URL bridge to Remark42 JWT cookies."""

    authentication_classes = [SessionAuthentication]
    permission_classes = [AllowAny]

    def get(self, request):
        site_id = request.session.pop("pyremark42_oauth_site", "")
        from_url = _safe_from_url(
            request.session.pop("pyremark42_oauth_from", _DEFAULT_OAUTH_REDIRECT),
            site_id,
            request,
        )
        provider = request.session.pop("pyremark42_oauth_provider", "oauth")
        handoff_txn = request.session.pop("pyremark42_oauth_txn", "")

        # Always read the Django session user that django-allauth just authenticated
        user = request.user
        if user is None or not user.is_authenticated:
            return redirect(from_url)
        name = user.get_full_name() or user.username
        uid = f"{provider}_{encode_id(f'{provider}:{user.pk}')}"
        principal = Remark42User(
            id=uid,
            name=name,
            picture="",
            admin=bool(user.is_staff or user.is_superuser),
            site_id=site_id,
            email=user.email or "",
            django_user=user,
        )
        jwt_token, xsrf_token = issue_auth_tokens(principal)

        resp = redirect(from_url)
        if handoff_txn:
            binding_cookie = _handoff_binding_cookie_name(handoff_txn, is_https=request.is_secure())
            provided_binding = request.COOKIES.get(binding_cookie, "")
            record = cache.get(f"{_HANDOFF_PREFIX}{handoff_txn}")
            expected_binding = (record or {}).get("binding", "")
            # Bind handoff completion strictly to the browser that started the popup
            if (
                record
                and record.get("state") == "pending"
                and expected_binding
                and provided_binding
                and secrets.compare_digest(provided_binding, expected_binding)
            ):
                record["state"] = "done"
                record["user_id"] = principal.id
                record["jwt"] = jwt_token
                record["xsrf"] = xsrf_token
                cache.set(f"{_HANDOFF_PREFIX}{handoff_txn}", record, timeout=_HANDOFF_TTL)
                resp.delete_cookie(binding_cookie, path="/")

        set_auth_cookies(resp, jwt_token, xsrf_token, request=request)
        return resp


class HandoffStartView(APIView):
    """GET /auth/handoff/start — PKCE OAuth handoff popup start page."""

    permission_classes = [AllowAny]

    def get(self, request):
        provider = request.GET.get("provider", "")
        site_id = request.GET.get("site", "")
        challenge = request.GET.get("challenge", "")
        from_url = _safe_from_url(
            request.GET.get("from", _DEFAULT_OAUTH_REDIRECT), site_id, request
        )

        if not _resolve_allauth_provider(provider) or not challenge:
            return redirect(
                f"/auth/{quote(provider)}/login?{urlencode({'site': site_id, 'from': from_url})}"
            )

        txn = secrets.token_urlsafe(24)
        binding = secrets.token_urlsafe(24)
        cache.set(
            f"{_HANDOFF_PREFIX}{txn}",
            {
                "state": "pending",
                "challenge": challenge,
                "binding": binding,
                "site": site_id,
                "created": time.time(),
            },
            timeout=_HANDOFF_TTL,
        )
        done_url = f"/auth/handoff/done?txn={quote(txn)}"
        qs = urlencode({"site": site_id, "from": done_url, "txn": txn})
        next_url = f"/auth/{quote(provider)}/login?{qs}"

        html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Sign in</title></head><body>
<script>
(function() {{
  var txn = {txn!r};
  var nextUrl = {next_url!r};
  if (window.opener) {{
    try {{
      window.opener.postMessage({{ type: 'remark42:handoff', txn: txn }}, window.location.origin);
    }} catch (e) {{}}
  }}
  window.location.replace(nextUrl);
}})();
</script>
</body></html>"""
        resp = HttpResponse(html)
        is_https = request.is_secure()
        resp.set_cookie(
            _handoff_binding_cookie_name(txn, is_https=is_https),
            binding,
            max_age=_HANDOFF_TTL,
            httponly=True,
            secure=is_https,
            samesite="Lax",
            path="/",
        )
        return resp


class HandoffDoneView(APIView):
    """GET /auth/handoff/done — closes the OAuth handoff popup."""

    permission_classes = [AllowAny]

    def get(self, request):
        html = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Signed in</title></head><body>
<script>window.close();</script>
<p>Sign-in complete. You may close this window.</p>
</body></html>"""
        return HttpResponse(html)


def _verify_pkce(verifier: str, challenge: str) -> bool:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(computed, challenge)


class HandoffStatusView(APIView):
    """POST /auth/handoff/status — check PKCE handoff transaction state."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        txn = (request.data or {}).get("txn", "")
        verifier = (request.data or {}).get("verifier", "")
        record = cache.get(f"{_HANDOFF_PREFIX}{txn}")
        if not record or not verifier or not _verify_pkce(verifier, record["challenge"]):
            return Response({"error": "not found"}, status=status.HTTP_404_NOT_FOUND)
        payload = {"status": record["state"]}
        if record["state"] == "done" and record.get("user_id"):
            payload["user"] = record["user_id"]
        return Response(payload)


class HandoffRedeemView(APIView):
    """POST /auth/handoff/redeem — exchange verified handoff transaction for cookies."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        txn = (request.data or {}).get("txn", "")
        verifier = (request.data or {}).get("verifier", "")
        key = f"{_HANDOFF_PREFIX}{txn}"
        record = cache.get(key)
        if (
            not record
            or record.get("state") != "done"
            or not _verify_pkce(verifier, record["challenge"])
        ):
            return Response({"error": "invalid handoff"}, status=status.HTTP_404_NOT_FOUND)
        cache.delete(key)
        resp = Response(status=status.HTTP_204_NO_CONTENT)
        set_auth_cookies(resp, record["jwt"], record["xsrf"], request=request)
        return resp


class HandoffCancelView(APIView):
    """POST /auth/handoff/cancel — cancel pending PKCE handoff transaction."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        txn = (request.data or {}).get("txn", "")
        verifier = (request.data or {}).get("verifier", "")
        key = f"{_HANDOFF_PREFIX}{txn}"
        record = cache.get(key)
        if record and verifier and _verify_pkce(verifier, record["challenge"]):
            cache.delete(key)
        return Response(status=status.HTTP_204_NO_CONTENT)

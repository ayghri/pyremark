"""Root-level HTML email action pages matching Remark42's anti-scanner confirm flow.

- GET/POST /email/unsubscribe.html?site=<site>&tkn=<jwt>
- GET/POST /email/subscribe.html?tkn=<jwt>
- GET/POST /email/login.html?tkn=<jwt>
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.http import HttpResponseNotAllowed
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from authentication.tokens import (
    Remark42User,
    consume_email_login_token,
    encode_id,
    issue_auth_tokens,
    parse_auth_token,
    parse_email_subscribe_token,
    parse_unsubscribe_token,
    set_auth_cookies,
)
from comments.models import SiteUserStatus
from sites_app.models import CommentSite

User = get_user_model()


def _email_page_response(request, context: dict, status_code: int = 200):
    resp = render(request, "comments/email_action.html", context, status=status_code)
    resp["Referrer-Policy"] = "no-referrer"
    resp["Content-Security-Policy"] = (
        "default-src 'none'; base-uri 'none'; form-action 'self'; "
        "style-src 'unsafe-inline'; frame-ancestors 'none';"
    )
    return resp


@method_decorator(csrf_exempt, name="dispatch")
class EmailUnsubscribePageView(View):
    """GET/POST /email/unsubscribe.html?site=<site>&tkn=<jwt>"""

    def head(self, request):
        """Reject HEAD on side-effecting GET route (Remark42 rejectHead parity)."""
        return HttpResponseNotAllowed(["GET", "POST"])

    def get(self, request):
        return self._handle(request, execute=True)

    def post(self, request):
        return self._handle(request, execute=True)

    def _handle(self, request, *, execute: bool):
        tkn = request.GET.get("tkn", "").strip()
        site_id = request.GET.get("site", "").strip()
        if not tkn:
            return _email_page_response(
                request,
                {"title": "Unsubscribe", "error": "Token parameter is required."},
                status_code=400,
            )

        claims = parse_unsubscribe_token(tkn)
        if not claims:
            return _email_page_response(
                request,
                {"title": "Unsubscribe", "error": "Invalid or expired unsubscribe token."},
                status_code=403,
            )

        if claims.get("site") != site_id:
            return _email_page_response(
                request,
                {"title": "Unsubscribe", "error": "Token was issued for another site."},
                status_code=403,
            )

        site = CommentSite.resolve(site_id)
        if not site:
            return _email_page_response(
                request,
                {"title": "Unsubscribe", "error": "Site not found."},
                status_code=400,
            )

        user_id = claims.get("user_id", "")
        address = claims.get("email", "")
        st = SiteUserStatus.objects.filter(site=site, user_id=user_id).first()
        if not st or st.email_subscription != address:
            return _email_page_response(
                request,
                {"title": "Unsubscribe", "error": "This address is not currently subscribed."},
                status_code=409,
            )

        if execute:
            st.email_subscription = ""
            st.save(update_fields=["email_subscription"])

        return _email_page_response(
            request,
            {
                "title": "Unsubscribed",
                "message": "You have been unsubscribed from reply email notifications.",
                "done": True,
            },
        )


@method_decorator(csrf_exempt, name="dispatch")
class EmailSubscribePageView(View):
    """GET/POST /email/subscribe.html?tkn=<jwt> — GET shows confirm button, POST confirms."""

    def get(self, request):
        return self._handle(request, execute=False)

    def post(self, request):
        return self._handle(request, execute=True)

    def _handle(self, request, *, execute: bool):
        tkn = request.GET.get("tkn", "").strip()
        if not tkn:
            return _email_page_response(
                request,
                {"title": "Confirm Subscription", "error": "Token parameter is required."},
                status_code=400,
            )

        claims = parse_email_subscribe_token(tkn)
        if not claims:
            return _email_page_response(
                request,
                {
                    "title": "Confirm Subscription",
                    "error": "Confirmation link is invalid or has expired.",
                },
                status_code=403,
            )

        site_id = claims.get("site", "")
        user_id = claims.get("user_id", "")
        address = claims.get("email", "")
        site = CommentSite.resolve(site_id)
        if not site:
            return _email_page_response(
                request,
                {"title": "Confirm Subscription", "error": "Site not found."},
                status_code=400,
            )

        st = SiteUserStatus.objects.filter(site=site, user_id=user_id).first()
        if st and st.is_currently_blocked:
            return _email_page_response(
                request,
                {"title": "Confirm Subscription", "error": "User is blocked."},
                status_code=403,
            )
        if st and st.email_subscription and st.email_subscription != address:
            return _email_page_response(
                request,
                {
                    "title": "Confirm Subscription",
                    "error": "A different email address is already confirmed for this account.",
                },
                status_code=409,
            )

        if execute:
            SiteUserStatus.objects.update_or_create(
                site=site, user_id=user_id, defaults={"email_subscription": address}
            )
            return _email_page_response(
                request,
                {
                    "title": "Subscription Confirmed",
                    "message": f"Email notifications enabled for {address} on {site.name}.",
                    "done": True,
                },
            )

        return _email_page_response(
            request,
            {
                "title": "Confirm Subscription",
                "message": f"Confirm email reply notifications to {address} for {site.name}?",
                "button_label": "Confirm Subscription",
                "done": False,
            },
        )


@method_decorator(csrf_exempt, name="dispatch")
class EmailLoginPageView(View):
    """GET/POST /email/login.html?tkn=<jwt> — GET shows sign-in button, POST signs in."""

    def get(self, request):
        tkn = request.GET.get("tkn", "").strip()
        if not tkn:
            return _email_page_response(
                request,
                {"title": "Sign In", "error": "Token parameter is required."},
                status_code=400,
            )
        claims = parse_auth_token(tkn)
        if not claims or claims.get("purpose") != "email_login":
            return _email_page_response(
                request,
                {"title": "Sign In", "error": "This sign-in link is invalid or has expired."},
                status_code=403,
            )
        return _email_page_response(
            request,
            {
                "title": "Sign In",
                "message": f"Sign in as {claims.get('user', '')} on {claims.get('site', '')}?",
                "button_label": "Sign In",
                "done": False,
            },
        )

    def post(self, request):
        tkn = request.GET.get("tkn", "").strip()
        if not tkn:
            return _email_page_response(
                request,
                {"title": "Sign In", "error": "Token parameter is required."},
                status_code=400,
            )
        claims = consume_email_login_token(tkn)
        if not claims:
            return _email_page_response(
                request,
                {
                    "title": "Sign In",
                    "error": "This sign-in link was already used or has expired.",
                },
                status_code=403,
            )

        address = claims["email"].lower()
        username = claims["user"]
        site_id = claims["site"]
        site = CommentSite.resolve(site_id)

        user_id = f"email_{encode_id(address)}"
        if site:
            st = SiteUserStatus.objects.filter(site=site, user_id=user_id).first()
            if st and st.is_currently_blocked:
                return _email_page_response(
                    request, {"title": "Sign In", "error": "User is blocked."}, status_code=403
                )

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
        resp = _email_page_response(
            request,
            {
                "title": "Signed In",
                "message": f"You are now signed in as {username}. You can return to the comments.",
                "done": True,
            },
        )
        set_auth_cookies(resp, jwt_token, xsrf_token, request=request)
        return resp

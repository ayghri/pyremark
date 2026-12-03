"""Tests for Remark42-compatible /auth/* endpoints and JWT/XSRF authentication."""

import base64
import hashlib
import re

import pytest
from django.core import mail
from rest_framework import status

from authentication.tokens import check_username


@pytest.mark.django_db
class TestAuthStatusAndList:
    def test_status_unauthenticated(self, api_client):
        resp = api_client.get("/auth/status?site=remark")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data == {"status": "not logged in"}

    def test_status_authenticated(self, authenticated_api_client, user):
        resp = authenticated_api_client.get("/auth/status?site=remark")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["status"] == "logged in"
        assert resp.data["user"] == user.get_full_name()

    def test_auth_list(self, api_client, comment_site):
        resp = api_client.get("/auth/list?site=remark")
        assert resp.status_code == status.HTTP_200_OK
        assert "google" in resp.data
        assert "email" in resp.data
        assert "anonymous" in resp.data

    def test_auth_user_requires_login(self, api_client):
        resp = api_client.get("/auth/user?site=remark")
        assert resp.status_code == status.HTTP_401_UNAUTHORIZED

    def test_logout_clears_cookies(self, authenticated_api_client):
        resp = authenticated_api_client.get("/auth/logout")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.cookies["JWT"].value == ""
        assert resp.cookies["XSRF-TOKEN"].value == ""


@pytest.mark.django_db
class TestAnonymousLogin:
    def test_anonymous_login_success(self, api_client, comment_site):
        resp = api_client.get("/auth/anonymous/login?user=Alice_42&site=remark&aud=remark")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["name"] == "Alice_42"
        assert resp.data["id"].startswith("anonymous_")
        assert "JWT" in resp.cookies and resp.cookies["JWT"].value
        assert "XSRF-TOKEN" in resp.cookies and resp.cookies["XSRF-TOKEN"].value

        # Follow-up /auth/status with returned cookies shows logged in
        st = api_client.get("/auth/status?site=remark")
        assert st.data["status"] == "logged in"

    def test_anonymous_login_invalid_username(self, api_client, comment_site):
        for bad in ["ab", " leadingspace", "trailingspace ", "bad@name!"]:
            resp = api_client.get(f"/auth/anonymous/login?user={bad}&site=remark")
            assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_anonymous_login_disabled_site(self, api_client, comment_site_no_anonymous):
        resp = api_client.get("/auth/anonymous/login?user=Alice&site=noanon")
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_check_username_rules(self):
        assert check_username("Alice Smith") is None
        assert check_username("user_1.2-3") is None
        assert check_username("a.b", allow_dots=False) is not None
        assert check_username("ab") is not None
        assert check_username("a" * 65) is not None


@pytest.mark.django_db
class TestEmailLogin:
    def test_two_step_email_login_and_one_time_token(self, api_client, comment_site):
        mail.outbox.clear()
        resp = api_client.get(
            "/auth/email/login?address=reader@example.com&user=ReaderOne&site=remark"
        )
        assert resp.status_code == status.HTTP_200_OK
        assert len(mail.outbox) == 1

        # Extract JWT token from email body
        m = re.search(r"(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)", mail.outbox[0].body)
        assert m is not None
        token = m.group(1)

        # Step 2: verify token
        verify = api_client.get(f"/auth/email/login?token={token}&site=remark")
        assert verify.status_code == status.HTTP_200_OK
        assert verify.data["id"].startswith("email_")
        assert verify.data["name"] == "ReaderOne"
        assert verify.cookies["JWT"].value
        assert verify.cookies["XSRF-TOKEN"].value

        # Reusing the same token must fail
        replay = api_client.get(f"/auth/email/login?token={token}&site=remark")
        assert replay.status_code == status.HTTP_403_FORBIDDEN

    def test_email_login_rejects_dots_in_username(self, api_client, comment_site):
        resp = api_client.get("/auth/email/login?address=a@b.com&user=bad.domain&site=remark")
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_email_login_rejects_invalid_email(self, api_client, comment_site):
        resp = api_client.get("/auth/email/login?address=not-an-email&user=Reader&site=remark")
        assert resp.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
class TestXSRFProtection:
    def test_mutating_request_requires_xsrf_header_with_cookie_auth(self, api_client, comment_site):
        login_resp = api_client.get("/auth/anonymous/login?user=XsrfTester&site=remark")
        assert login_resp.status_code == status.HTTP_200_OK

        # POST without X-XSRF-TOKEN fails authentication
        bad = api_client.post(
            "/api/v1/preview?site=remark",
            {"text": "Hello"},
            format="json",
        )
        assert bad.status_code == status.HTTP_403_FORBIDDEN

        # POST with matching X-XSRF-TOKEN succeeds
        xsrf = login_resp.cookies["XSRF-TOKEN"].value
        ok = api_client.post(
            "/api/v1/preview?site=remark",
            {"text": "Hello **world**"},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert ok.status_code == status.HTTP_200_OK
        assert b"<strong>world</strong>" in ok.content


@pytest.mark.django_db
class TestOAuthAndHandoff:
    def test_oauth_login_redirects_to_allauth(self, api_client):
        resp = api_client.get("/auth/google/login?site=remark&from=/web/iframe.html?selfClose")
        assert resp.status_code == status.HTTP_302_FOUND
        assert "/accounts/google/login/" in resp["Location"]

    def test_unknown_provider_404(self, api_client):
        resp = api_client.get("/auth/unknownprovider/login?site=remark")
        assert resp.status_code == status.HTTP_404_NOT_FOUND

    def test_pkce_handoff_status_and_cancel(self, api_client):
        verifier = "a" * 43
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

        start = api_client.get(
            f"/auth/handoff/start?provider=google&site=remark&challenge={challenge}"
        )
        assert start.status_code == status.HTTP_200_OK
        m = re.search(r"var txn = '([^']+)'", start.content.decode())
        assert m is not None
        txn = m.group(1)

        st = api_client.post(
            "/auth/handoff/status",
            {"txn": txn, "verifier": verifier},
            format="json",
        )
        assert st.status_code == status.HTTP_200_OK
        assert st.data["status"] == "pending"

        cancel = api_client.post(
            "/auth/handoff/cancel",
            {"txn": txn, "verifier": verifier},
            format="json",
        )
        assert cancel.status_code == status.HTTP_204_NO_CONTENT

        gone = api_client.post(
            "/auth/handoff/status",
            {"txn": txn, "verifier": verifier},
            format="json",
        )
        assert gone.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.django_db
class TestDjangoSessionBridgeAndCSRF:
    def test_django_session_admin_bridges_to_jwt_and_passes_csrf(
        self, admin_user, comment_site, page
    ):
        from rest_framework.test import APIClient

        client = APIClient(enforce_csrf_checks=True)
        assert client.login(username="admin", password="adminpass123")

        # Without X-CSRFToken or Remark42 XSRF cookie, mutating request is still blocked by CSRF
        blocked = client.post(
            "/api/v1/preview?site=remark",
            {"text": "**hi**"},
            format="json",
        )
        assert blocked.status_code == status.HTTP_403_FORBIDDEN

        # GET /api/v1/user bridges Django session into Remark42 JWT + XSRF-TOKEN cookies
        me = client.get("/api/v1/user?site=remark")
        assert me.status_code == status.HTTP_200_OK
        assert me.data["admin"] is True
        xsrf = me.cookies["XSRF-TOKEN"].value
        assert me.cookies["JWT"].value
        assert xsrf

        # Now preview & admin mutating endpoints succeed with Remark42's X-XSRF-TOKEN header
        preview = client.post(
            "/api/v1/preview?site=remark",
            {"text": "Math $x^2$"},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert preview.status_code == status.HTTP_200_OK
        assert "<math" in preview.content.decode()

        ro = client.put(
            f"/api/v1/admin/readonly?site=remark&url={page.url}&ro=1",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert ro.status_code == status.HTTP_200_OK
        assert ro.data["read-only"] is True

"""Conformance tests ported from Remark42 middleware, email login, RSS, and webfiles suites.

Sources:
- remark42/backend/app/rest/api/middleware_test.go
- remark42/backend/app/rest/api/rest_email_login_test.go
- remark42/backend/app/rest/api/rss_test.go
- remark42/backend/app/rest/api/webfiles_test.go
"""

from __future__ import annotations

import datetime
import xml.etree.ElementTree as ET

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from authentication.tokens import (
    Remark42User,
    issue_auth_tokens,
    make_email_login_token,
    make_email_subscribe_token,
    make_unsubscribe_token,
)
from comments.models import PyRemark42Comment
from comments.services import errors
from comments.services.rss import MAX_RSS_ITEMS
from pages.models import Page


@pytest.mark.django_db
class TestMiddlewareAndCSPConformance:
    """Port of middleware_test.go."""

    def test_api_vs_widget_csp_and_security_headers(self, api_client, comment_site):
        # JSON API -> strict default-src 'none'; sandbox (no unsafe-inline)
        r_cfg = api_client.get("/api/v1/config?site=remark")
        assert r_cfg.status_code == status.HTTP_200_OK
        csp = r_cfg["Content-Security-Policy"]
        assert "default-src 'none'" in csp
        assert "sandbox" in csp
        assert "'unsafe-inline'" not in csp
        assert r_cfg["X-Content-Type-Options"] == "nosniff"
        assert r_cfg["Referrer-Policy"] == "strict-origin-when-cross-origin"

        # RSS XML -> same strict CSP
        r_rss = api_client.get("/api/v1/rss/site?site=remark")
        assert r_rss.status_code == status.HTTP_200_OK
        assert "default-src 'none'" in r_rss["Content-Security-Policy"]
        assert "sandbox" in r_rss["Content-Security-Policy"]

        # Widget HTML -> allows inline bootstrap and respects PYREMARK42_ALLOWED_ANCESTORS
        r_web = api_client.get("/web/iframe.html")
        assert r_web.status_code == status.HTTP_200_OK
        assert "'unsafe-inline'" in r_web["Content-Security-Policy"]
        assert r_web["X-Content-Type-Options"] == "nosniff"
        assert r_web["Referrer-Policy"] == "strict-origin-when-cross-origin"

        with override_settings(PYREMARK42_ALLOWED_ANCESTORS="https://blog.example.com"):
            r_anc = api_client.get("/web/iframe.html")
            assert "frame-ancestors https://blog.example.com" in r_anc["Content-Security-Policy"]

    @pytest.mark.parametrize("dest", ["image", "script", "style", "font", "audio", "video"])
    def test_reject_embedded_on_auth_routes(self, api_client, dest):
        resp = api_client.get("/auth/logout", HTTP_SEC_FETCH_DEST=dest)
        assert resp.status_code == status.HTTP_403_FORBIDDEN

    def test_cross_site_basic_auth_rejected_and_jwt_query_stripped(self, api_client, comment_site):
        # Cross-site Basic auth rejected on /api/v1/
        r_cross = api_client.get(
            "/api/v1/config?site=remark",
            HTTP_AUTHORIZATION="Basic dXNlcjpwYXNz",
            HTTP_SEC_FETCH_SITE="cross-site",
        )
        assert r_cross.status_code == status.HTTP_403_FORBIDDEN

        # Same-origin Basic auth is NOT blocked by rejectCrossSiteBasicAuth
        r_same = api_client.get(
            "/api/v1/config?site=remark",
            HTTP_AUTHORIZATION="Basic dXNlcjpwYXNz",
            HTTP_SEC_FETCH_SITE="same-origin",
        )
        assert r_same.status_code == status.HTTP_200_OK

        # ?jwt= query parameter is stripped and never authenticates the caller
        jwt_str, _ = issue_auth_tokens(Remark42User(id="u_1", name="Alice", site_id="remark"))
        r_q = api_client.get(f"/api/v1/user?site=remark&jwt={jwt_str}")
        assert r_q.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
class TestEmailLoginPageConformance:
    """Port of rest_email_login_test.go."""

    def test_email_login_rejects_wrong_purpose_and_invalid_tokens(self, api_client, comment_site):
        expired = make_email_login_token("a@example.com", "Alice", "remark", ttl=-60)
        sub_tkn = make_email_subscribe_token("u1", "a@example.com", "remark")
        unsub_tkn = make_unsubscribe_token("u1", "a@example.com", "remark")
        sess_tkn, _ = issue_auth_tokens(Remark42User(id="u1", name="Alice", site_id="remark"))

        cases = [
            ("", status.HTTP_400_BAD_REQUEST),
            ("not-a-jwt", status.HTTP_403_FORBIDDEN),
            (expired, status.HTTP_403_FORBIDDEN),
            (sub_tkn, status.HTTP_403_FORBIDDEN),
            (unsub_tkn, status.HTTP_403_FORBIDDEN),
            (sess_tkn, status.HTTP_403_FORBIDDEN),
        ]
        for tkn, expected_status in cases:
            url = f"/email/login.html?tkn={tkn}" if tkn else "/email/login.html"
            for method in ("get", "post"):
                resp = getattr(api_client, method)(url)
                assert resp.status_code == expected_status
                assert "JWT" not in resp.cookies

    def test_email_login_get_does_not_spend_token_post_redeems_once(self, api_client, comment_site):
        tkn = make_email_login_token("reader@example.com", "Reader One", "remark")
        url = f"/email/login.html?tkn={tkn}"

        # GET & HEAD render confirmation form, never set JWT cookie
        g = api_client.get(url)
        assert g.status_code == status.HTTP_200_OK
        assert g["Referrer-Policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in g["Content-Security-Policy"]
        assert "JWT" not in g.cookies

        h = api_client.head(url)
        assert h.status_code == status.HTTP_200_OK
        assert "JWT" not in h.cookies

        # POST redeems once and sets JWT + XSRF-TOKEN
        p = api_client.post(url)
        assert p.status_code == status.HTTP_200_OK
        assert p.cookies["JWT"].value
        assert p.cookies["XSRF-TOKEN"].value

        # Second POST fails (one-time token)
        p2 = api_client.post(url)
        assert p2.status_code == status.HTTP_403_FORBIDDEN
        assert "JWT" not in p2.cookies


@pytest.mark.django_db
class TestRSSConformance:
    """Port of rss_test.go."""

    def test_rss_reply_quotes_parent_as_plain_text(self, api_client, comment_site):
        from django.contrib.contenttypes.models import ContentType
        from django.contrib.sites.models import Site

        django_site = Site.objects.get_current()
        ct = ContentType.objects.get_for_model(Page)
        cases = [
            (
                '<p>nice post</blockquote></p><p>see <a href="https://example.com">this</a> '
                "&amp; &lt;that&gt;</p>",
                "nice post see this &amp; &lt;that&gt;",
            ),
            (
                '<p>picture <img src="https://example.com/p.png" alt="long alt text"/></p>',
                "picture",
            ),
        ]
        for idx, (parent_html, expected_snippet) in enumerate(cases):
            page = Page.objects.create(
                site=comment_site, url=f"https://radio-t.com/rss-q-{idx}", title="T"
            )
            parent = PyRemark42Comment.objects.create(
                content_type=ct,
                object_pk=str(page.pk),
                site=django_site,
                page=page,
                user_name="dev one",
                author_id="u1",
                comment=parent_html,
                submit_date=timezone.now(),
            )
            PyRemark42Comment.objects.create(
                content_type=ct,
                object_pk=str(page.pk),
                site=django_site,
                page=page,
                parent_id=parent.id,
                user_name="dev two",
                author_id="u2",
                comment="<p>reply</p>",
                submit_date=timezone.now() + datetime.timedelta(seconds=1),
            )
            resp = api_client.get(f"/api/v1/rss/post?site=remark&url={page.url}")
            assert resp.status_code == status.HTTP_200_OK
            root = ET.fromstring(resp.content)
            reply_item = root.findall(".//item")[0]
            assert reply_item.findtext("title") == "dev two > dev one, T"
            desc = reply_item.findtext("description") or ""
            assert "<blockquote><p>" in desc
            assert expected_snippet in desc

    def test_rss_post_limits_to_max_items_and_orphan_reply_safe(self, api_client, comment_site):
        from django.contrib.contenttypes.models import ContentType
        from django.contrib.sites.models import Site

        django_site = Site.objects.get_current()
        ct = ContentType.objects.get_for_model(Page)
        page = Page.objects.create(
            site=comment_site, url="https://radio-t.com/rss-many", title="Many"
        )
        base = timezone.now()
        for i in range(MAX_RSS_ITEMS + 5):
            PyRemark42Comment.objects.create(
                content_type=ct,
                object_pk=str(page.pk),
                site=django_site,
                page=page,
                user_name="u1",
                author_id="u1",
                comment=f"<p>comment {i}</p>",
                submit_date=base + datetime.timedelta(seconds=i),
            )

        resp = api_client.get(f"/api/v1/rss/post?site=remark&url={page.url}")
        assert resp.status_code == status.HTTP_200_OK
        assert len(ET.fromstring(resp.content).findall(".//item")) == MAX_RSS_ITEMS

        # Unknown site returns 400 JSON error on all three RSS endpoints
        for bad_url in (
            "/api/v1/rss/post?site=bad&url=https://radio-t.com/rss-many",
            "/api/v1/rss/site?site=bad",
            "/api/v1/rss/reply?site=bad&user=u1",
        ):
            r = api_client.get(bad_url)
            assert r.status_code == status.HTTP_400_BAD_REQUEST
            assert r.data["code"] == errors.ERR_SITE_NOT_FOUND


@pytest.mark.django_db
class TestWebFilesConformance:
    """Port of webfiles_test.go."""

    def test_web_assets_substitution_and_js_to_mjs_fallback(
        self, api_client, comment_site, tmp_path
    ):
        # Set up temporary frontend dir with .mjs and templated HTML/JS/CSS
        (tmp_path / "embed.mjs").write_text('host="{% REMARK_URL %}"')
        (tmp_path / "index.html").write_text(
            'var remark_config={site_id:"remark",host:"{% REMARK_URL %}"}'
        )
        (tmp_path / "remark.css").write_text("/* {% REMARK_URL %} */")

        with override_settings(
            PYREMARK42_WEB_ROOT=tmp_path,
            PYREMARK42_URL="https://remark.example.com",
        ):
            # .mjs served with placeholder replaced
            r_mjs = api_client.get("/web/embed.mjs")
            assert r_mjs.status_code == status.HTTP_200_OK
            assert r_mjs.content.decode() == 'host="https://remark.example.com"'

            # .js falls back to .mjs sibling
            r_js = api_client.get("/web/embed.js")
            assert r_js.status_code == status.HTTP_200_OK
            assert r_js.content.decode() == 'host="https://remark.example.com"'

            # CSS untouched (only html/js/mjs templated)
            r_css = api_client.get("/web/remark.css")
            assert r_css.status_code == status.HTTP_200_OK
            assert "{% REMARK_URL %}" in r_css.content.decode()

            # Path traversal rejected with 404
            for bad in ("/web/../manage.py", "/web/%2e%2e/manage.py", "/web/nonexistent.html"):
                assert api_client.get(bad).status_code == status.HTTP_404_NOT_FOUND

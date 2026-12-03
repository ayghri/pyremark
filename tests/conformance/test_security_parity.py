"""Security and parity conformance tests matching Remark42 hardening.

Covers:
- TRUSTED_PROXIES real-IP middleware & spoofing header stripping (middleware_test.go)
- rejectHead on side-effecting GET routes (/api/v1/admin/deleteme, /email/unsubscribe.html)
- Dynamic django-allauth provider resolution, open-redirect guard, and PKCE handoff browser binding
- ADMIN_PASSWD HTTP Basic Auth (and cross-site Basic Auth rejection)
- Reply depth parent-chain walk (max_thread_level + orphan chain 500) & AUTO_FETCH_TITLE
- External image proxy auto-rewriting, preview picture existence check, orphan picture cleanup
- WordPress WXR HTML converter (no Markdown, autop, autolink <= 2000 chars)
"""

from __future__ import annotations

import base64
import hashlib
import re
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlparse

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.models import Site
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from rest_framework import status

from authentication.tokens import (
    Remark42User,
    issue_auth_tokens,
    make_deleteme_token,
    make_unsubscribe_token,
    set_auth_cookies,
)
from authentication.views import _handoff_binding_cookie_name, _resolve_allauth_provider
from comments.models import PyRemark42Comment, SiteUserStatus, UploadedImage
from comments.services import errors
from comments.services.images import verify_proxy_params
from comments.services.migrator import _wp_comment_html, import_wordpress
from pages.models import Page
from pyremark42.middleware import parse_trusted_proxies, resolve_real_ip, trusts_any_peer

User = get_user_model()

VALID_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _auth_client(client, user: Remark42User):
    jwt_tkn, xsrf_tkn = issue_auth_tokens(user)
    from django.http import HttpResponse

    dummy = HttpResponse()
    set_auth_cookies(dummy, jwt_tkn, xsrf_tkn)
    for name, morsel in dummy.cookies.items():
        client.cookies[name] = morsel.value
    return xsrf_tkn


class TestTrustedProxiesRealIP:
    """Port of Remark42 middleware_test.go realIPMiddleware & ParseTrustedProxies."""

    def test_parse_trusted_proxies_and_trusts_any_peer(self):
        nets = parse_trusted_proxies("127.0.0.1, 10.0.0.0/8, ::1")
        assert len(nets) == 3
        assert trusts_any_peer(nets) is False

        wildcard = parse_trusted_proxies("*")
        assert trusts_any_peer(wildcard) is True

        cidr_all = parse_trusted_proxies(["0.0.0.0/0"])
        assert trusts_any_peer(cidr_all) is True

    def test_resolve_real_ip_untrusted_peer_ignores_spoofed_headers(self):
        nets = parse_trusted_proxies(["10.0.0.0/8", "127.0.0.1/32"])
        resolved = resolve_real_ip(
            remote_addr="203.0.113.50",
            x_real_ip="198.51.100.1",
            x_forwarded_for="198.51.100.2, 10.0.0.1",
            trusted_networks=nets,
        )
        assert resolved == "203.0.113.50"

    def test_resolve_real_ip_trusted_peer_walks_xff_right_to_left(self):
        nets = parse_trusted_proxies(["10.0.0.0/8", "172.16.0.0/12"])
        # Client spoofed leftmost 1.2.3.4; real client is 203.0.113.9 behind two proxies
        resolved = resolve_real_ip(
            remote_addr="10.0.0.5",
            x_real_ip="",
            x_forwarded_for="1.2.3.4, 203.0.113.9, 172.16.0.2",
            trusted_networks=nets,
        )
        assert resolved == "203.0.113.9"

        # Valid X-Real-IP takes precedence from trusted proxy
        resolved_xri = resolve_real_ip(
            remote_addr="10.0.0.5",
            x_real_ip="203.0.113.77",
            x_forwarded_for="1.2.3.4, 172.16.0.2",
            trusted_networks=nets,
        )
        assert resolved_xri == "203.0.113.77"

        # Malformed trailing XFF falls back safely to socket peer
        resolved_bad = resolve_real_ip(
            remote_addr="10.0.0.5",
            x_real_ip="",
            x_forwarded_for="203.0.113.9, not-an-ip",
            trusted_networks=nets,
        )
        assert resolved_bad == "10.0.0.5"

    @pytest.mark.django_db
    def test_middleware_strips_spoofed_headers_and_pins_remote_addr(self, api_client, comment_site):
        user = Remark42User(id="u_ip", name="IPUser", site_id="remark")
        xsrf = _auth_client(api_client, user)

        with override_settings(PYREMARK42_TRUSTED_PROXIES=["10.0.0.0/8"]):
            # Untrusted peer trying to spoof X-Forwarded-For / X-Real-IP / CF-Connecting-IP
            r1 = api_client.post(
                "/api/v1/comment?site=remark",
                {
                    "text": "from untrusted",
                    "locator": {"site": "remark", "url": "https://ex.com/ip1"},
                },
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
                REMOTE_ADDR="198.51.100.44",
                HTTP_X_FORWARDED_FOR="203.0.113.99",
                HTTP_X_REAL_IP="203.0.113.99",
                HTTP_CF_CONNECTING_IP="203.0.113.99",
            )
            assert r1.status_code == status.HTTP_201_CREATED
            c1 = PyRemark42Comment.objects.get(pk=r1.data["id"])
            assert c1.ip_address == "198.51.100.44"

            # Trusted proxy peer forwarding real client IP
            r2 = api_client.post(
                "/api/v1/comment?site=remark",
                {
                    "text": "from trusted",
                    "locator": {"site": "remark", "url": "https://ex.com/ip2"},
                },
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
                REMOTE_ADDR="10.1.2.3",
                HTTP_X_FORWARDED_FOR="1.1.1.1, 203.0.113.88, 10.9.9.9",
            )
            assert r2.status_code == status.HTTP_201_CREATED
            c2 = PyRemark42Comment.objects.get(pk=r2.data["id"])
            assert c2.ip_address == "203.0.113.88"


@pytest.mark.django_db
class TestRejectHeadSideEffects:
    """HEAD must return 405 without triggering destructive GET side effects."""

    def test_head_on_admin_deleteme_returns_405_and_preserves_comments(
        self, api_client, comment_site
    ):
        user = Remark42User(id="u_del", name="KeepMe", site_id="remark")
        xsrf = _auth_client(api_client, user)
        r = api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "precious", "locator": {"site": "remark", "url": "https://ex.com/h1"}},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert r.status_code == status.HTTP_201_CREATED
        cid = r.data["id"]

        admin = Remark42User(id="admin_1", name="Admin", admin=True, site_id="remark")
        _auth_client(api_client, admin)
        token = make_deleteme_token(user, "remark")

        head_resp = api_client.head(f"/api/v1/admin/deleteme?site=remark&token={token}")
        assert head_resp.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        assert PyRemark42Comment.objects.get(pk=cid).is_deleted is False

    def test_head_on_email_unsubscribe_returns_405_and_keeps_subscription(
        self, api_client, comment_site
    ):
        SiteUserStatus.objects.create(
            site=comment_site, user_id="u_sub", email_subscription="sub@example.com"
        )
        token = make_unsubscribe_token("u_sub", "sub@example.com", "remark")

        head_resp = api_client.head(f"/email/unsubscribe.html?site=remark&tkn={token}")
        assert head_resp.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
        st = SiteUserStatus.objects.get(site=comment_site, user_id="u_sub")
        assert st.email_subscription == "sub@example.com"


@pytest.mark.django_db
class TestAllauthDynamicProvidersAndPKCEBinding:
    """Dynamic django-allauth provider lookup, open-redirect guard, and PKCE browser binding."""

    def test_dynamic_allauth_provider_resolution(self, api_client):
        assert _resolve_allauth_provider("google") == "google"
        assert _resolve_allauth_provider("github") == "github"
        assert _resolve_allauth_provider("discord") == "discord"
        assert _resolve_allauth_provider("twitter") == "twitter_oauth2"
        assert _resolve_allauth_provider("twitter_oauth2") == "twitter_oauth2"
        assert _resolve_allauth_provider("nonexistent_provider") is None

        resp = api_client.get("/auth/nonexistent_provider/login?site=remark")
        assert resp.status_code == status.HTTP_404_NOT_FOUND

    def test_oauth_open_redirect_blocked(self, api_client, comment_site):
        resp = api_client.get("/auth/github/login?site=remark&from=https://evil.example.org/phish")
        assert resp.status_code == status.HTTP_302_FOUND
        assert api_client.session["pyremark42_oauth_from"] == "/web/iframe.html?selfClose"

        # Allowed relative path is preserved
        encoded_from = quote("/web/iframe.html?ok=1", safe="")
        resp_ok = api_client.get(f"/auth/github/login?site=remark&from={encoded_from}")
        assert resp_ok.status_code == status.HTTP_302_FOUND
        assert api_client.session["pyremark42_oauth_from"] == "/web/iframe.html?ok=1"

    def test_pkce_handoff_requires_browser_binding_cookie(self, api_client, comment_site):
        verifier = "a-very-long-pkce-code-verifier-value-1234567890"
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        start = api_client.get(
            f"/auth/handoff/start?provider=github&site=remark&challenge={challenge}"
        )
        assert start.status_code == status.HTTP_200_OK
        m = re.search(r"var txn = '([^']+)'", start.content.decode("utf-8"))
        assert m, "txn missing from handoff start HTML"
        txn = m.group(1)

        cookie_name = _handoff_binding_cookie_name(txn, is_https=False)
        assert cookie_name in start.cookies
        binding_val = start.cookies[cookie_name].value

        # Simulate another browser completing OAuth without the binding cookie -> stays pending
        dj_user = User.objects.create_user(username="oauth_u1", email="o1@example.com")
        api_client.force_login(dj_user)
        sess = api_client.session
        sess["pyremark42_oauth_site"] = "remark"
        sess["pyremark42_oauth_from"] = f"/auth/handoff/done?txn={txn}"
        sess["pyremark42_oauth_provider"] = "github"
        sess["pyremark42_oauth_txn"] = txn
        sess.save()

        api_client.cookies.pop(cookie_name, None)
        api_client.get("/auth/oauth/complete")
        st_unmatched = api_client.post(
            "/auth/handoff/status", {"txn": txn, "verifier": verifier}, format="json"
        )
        assert st_unmatched.status_code == status.HTTP_200_OK
        assert st_unmatched.data["status"] == "pending"

        # Now complete OAuth in the ORIGINAL browser (with matching binding cookie) -> done
        sess = api_client.session
        sess["pyremark42_oauth_site"] = "remark"
        sess["pyremark42_oauth_from"] = f"/auth/handoff/done?txn={txn}"
        sess["pyremark42_oauth_provider"] = "github"
        sess["pyremark42_oauth_txn"] = txn
        sess.save()
        api_client.cookies[cookie_name] = binding_val

        complete = api_client.get("/auth/oauth/complete")
        assert complete.status_code == status.HTTP_302_FOUND
        assert "JWT" in complete.cookies
        assert cookie_name in complete.cookies
        assert complete.cookies[cookie_name].value == ""
        st_matched = api_client.post(
            "/auth/handoff/status", {"txn": txn, "verifier": verifier}, format="json"
        )
        assert st_matched.status_code == status.HTTP_200_OK
        assert st_matched.data["status"] == "done"

        # Redeem with matching PKCE verifier succeeds and sets JWT
        redeem = api_client.post(
            "/auth/handoff/redeem", {"txn": txn, "verifier": verifier}, format="json"
        )
        assert redeem.status_code == status.HTTP_204_NO_CONTENT
        assert "JWT" in redeem.cookies


@pytest.mark.django_db
class TestAdminBasicAuth:
    """PYREMARK42_ADMIN_PASSWD HTTP Basic Auth with cross-site guard."""

    def test_admin_basic_auth_allows_same_origin_and_blocks_cross_site(
        self, api_client, comment_site
    ):
        good_creds = base64.b64encode(b"admin:super-secret").decode("ascii")
        bad_creds = base64.b64encode(b"admin:wrong").decode("ascii")

        with override_settings(PYREMARK42_ADMIN_PASSWD="super-secret"):
            # Wrong password -> 401
            r_bad = api_client.get(
                "/api/v1/admin/blocked?site=remark",
                HTTP_AUTHORIZATION=f"Basic {bad_creds}",
            )
            assert r_bad.status_code == status.HTTP_401_UNAUTHORIZED

            # Correct password, same-origin -> 200
            r_ok = api_client.get(
                "/api/v1/admin/blocked?site=remark",
                HTTP_AUTHORIZATION=f"Basic {good_creds}",
            )
            assert r_ok.status_code == status.HTTP_200_OK

            # Correct password, cross-site browser request -> 403 by rejectCrossSiteBasicAuth
            r_cross = api_client.get(
                "/api/v1/admin/blocked?site=remark",
                HTTP_AUTHORIZATION=f"Basic {good_creds}",
                HTTP_SEC_FETCH_SITE="cross-site",
            )
            assert r_cross.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.django_db
class TestReplyDepthAndAutoTitle:
    """Reply depth parent-chain walk (400 / 500) and PYREMARK42_AUTO_FETCH_TITLE."""

    def test_reply_exceeding_max_thread_level_rejected_with_400(self, api_client, comment_site):
        comment_site.max_thread_level = 2
        comment_site.save()

        user = Remark42User(id="u_depth", name="Deep", site_id="remark")
        xsrf = _auth_client(api_client, user)
        url = "https://ex.com/depth"

        # Level 0 (root)
        r0 = api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "root", "locator": {"site": "remark", "url": url}},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert r0.status_code == status.HTTP_201_CREATED
        # Level 1
        r1 = api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "lvl1", "pid": r0.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert r1.status_code == status.HTTP_201_CREATED
        # Level 2
        r2 = api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "lvl2", "pid": r1.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert r2.status_code == status.HTTP_201_CREATED
        # Level 3 -> exceeds max_thread_level=2 -> 400 ERR_COMMENT_VALIDATION
        r3 = api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "too deep", "pid": r2.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert r3.status_code == status.HTTP_400_BAD_REQUEST
        assert r3.data["code"] == errors.ERR_COMMENT_VALIDATION

    def test_reply_to_broken_orphan_chain_returns_500(self, api_client, comment_site):
        django_site = Site.objects.get_current()
        ct = ContentType.objects.get_for_model(Page)
        page = Page.objects.create(site=comment_site, url="https://ex.com/orphan", title="O")
        # Create a comment and corrupt its parent_id to simulate a broken orphan DB chain
        orphan = PyRemark42Comment.objects.create(
            content_type=ct,
            object_pk=str(page.pk),
            site=django_site,
            page=page,
            user_name="ghost",
            author_id="u_g",
            comment="<p>orphan</p>",
            submit_date=timezone.now(),
        )
        PyRemark42Comment.objects.filter(pk=orphan.pk).update(parent_id=999999)

        user = Remark42User(id="u_r", name="Replier", site_id="remark")
        xsrf = _auth_client(api_client, user)
        resp = api_client.post(
            "/api/v1/comment?site=remark",
            {
                "text": "reply",
                "pid": str(orphan.id),
                "locator": {"site": "remark", "url": page.url},
            },
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert resp.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert resp.data["code"] == errors.ERR_INTERNAL

    def test_auto_fetch_title_populates_comment_and_page_title(self, api_client, comment_site):
        user = Remark42User(id="u_title", name="Titler", site_id="remark")
        xsrf = _auth_client(api_client, user)

        with (
            override_settings(PYREMARK42_AUTO_FETCH_TITLE=True),
            patch("comments.api.views.fetch_page_title", return_value="Fetched Blog Title"),
        ):
            resp = api_client.post(
                "/api/v1/comment?site=remark",
                {"text": "hello", "locator": {"site": "remark", "url": "https://ex.com/post-t"}},
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert resp.status_code == status.HTTP_201_CREATED
            assert resp.data["title"] == "Fetched Blog Title"
            assert Page.objects.get(site=comment_site, url="https://ex.com/post-t").title == (
                "Fetched Blog Title"
            )


@pytest.mark.django_db
class TestImageProxyRewritingAndOrphanCleanup:
    """External image proxy rewriting, preview missing-picture check, orphan picture cleanup."""

    def test_external_image_proxy_rewriting_on_preview_create_and_edit(
        self, api_client, comment_site
    ):
        user = Remark42User(id="u_img", name="Imager", site_id="remark")
        xsrf = _auth_client(api_client, user)
        md = "Look: ![cat](https://cdn.example.com/cat.png)"

        with override_settings(
            PYREMARK42_EXTERNAL_IMAGE_PROXY=True, PYREMARK42_URL="https://comments.example.com"
        ):
            # Preview uses expiring signature (&exp=...&sig=...)
            prev = api_client.post(
                "/api/v1/preview?site=remark",
                {"text": md, "locator": {"site": "remark", "url": "https://ex.com/img"}},
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert prev.status_code == status.HTTP_200_OK
            prev_html = prev.content.decode("utf-8")
            m_prev = re.search(r'src="([^"]+)"', prev_html)
            assert m_prev and "/api/v1/img?" in m_prev.group(1)
            qs_prev = parse_qs(urlparse(m_prev.group(1).replace("&amp;", "&")).query)
            assert "exp" in qs_prev and "sig" in qs_prev
            assert (
                verify_proxy_params(qs_prev["src"][0], qs_prev["sig"][0], exp_raw=qs_prev["exp"][0])
                == "https://cdn.example.com/cat.png"
            )

            # Create uses permanent signature (&sig=... without &exp=)
            cr = api_client.post(
                "/api/v1/comment?site=remark",
                {"text": md, "locator": {"site": "remark", "url": "https://ex.com/img"}},
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert cr.status_code == status.HTTP_201_CREATED
            m_cr = re.search(r'src="([^"]+)"', cr.data["text"])
            assert m_cr and "/api/v1/img?" in m_cr.group(1)
            qs_cr = parse_qs(urlparse(m_cr.group(1).replace("&amp;", "&")).query)
            assert "exp" not in qs_cr and "sig" in qs_cr
            assert (
                verify_proxy_params(qs_cr["src"][0], qs_cr["sig"][0])
                == "https://cdn.example.com/cat.png"
            )

    def test_preview_missing_uploaded_picture_returns_400_code_20(self, api_client, comment_site):
        user = Remark42User(id="u_miss", name="Missing", site_id="remark")
        xsrf = _auth_client(api_client, user)
        resp = api_client.post(
            "/api/v1/preview?site=remark",
            {
                "text": "![nope](https://comments.example.com/api/v1/picture/abc123/doesnotexist.png)",
                "locator": {"site": "remark", "url": "https://ex.com/miss"},
            },
            format="json",
            HTTP_X_XSRF_TOKEN=xsrf,
        )
        assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert resp.data["code"] == errors.ERR_IMG_NOT_FOUND

    def test_orphan_picture_cleanup_on_edit_and_delete(self, api_client, comment_site, tmp_path):
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            user = Remark42User(id="u_pic", name="PicUser", site_id="remark")
            xsrf = _auth_client(api_client, user)

            def _upload() -> str:
                f = SimpleUploadedFile("p.png", VALID_PNG_1X1, content_type="image/png")
                r = api_client.post(
                    "/api/v1/picture?site=remark",
                    {"file": f},
                    format="multipart",
                    HTTP_X_XSRF_TOKEN=xsrf,
                )
                assert r.status_code == status.HTTP_200_OK
                return r.data["id"]

            pic_edit_removed = _upload()
            pic_shared = _upload()
            pic_delete_only = _upload()

            url = "https://ex.com/pics"
            host = "https://comments.example.com"
            # Comment 1 uses pic_edit_removed + pic_shared
            c1 = api_client.post(
                "/api/v1/comment?site=remark",
                {
                    "text": (
                        f"![a]({host}/api/v1/picture/{pic_edit_removed}) "
                        f"![b]({host}/api/v1/picture/{pic_shared})"
                    ),
                    "locator": {"site": "remark", "url": url},
                },
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert c1.status_code == status.HTTP_201_CREATED

            # Comment 2 uses pic_shared + pic_delete_only
            c2 = api_client.post(
                "/api/v1/comment?site=remark",
                {
                    "text": (
                        f"![b]({host}/api/v1/picture/{pic_shared}) "
                        f"![c]({host}/api/v1/picture/{pic_delete_only})"
                    ),
                    "locator": {"site": "remark", "url": url},
                },
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert c2.status_code == status.HTTP_201_CREATED

            # Editing c1 to remove pic_edit_removed deletes only pic_edit_removed
            upd = api_client.put(
                f"/api/v1/comment/{c1.data['id']}?site=remark&url={url}",
                {"text": "no pictures anymore"},
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert upd.status_code == status.HTTP_200_OK
            assert not UploadedImage.objects.filter(
                user_hash=pic_edit_removed.split("/")[0],
                image_id=pic_edit_removed.split("/")[1],
            ).exists()
            assert UploadedImage.objects.filter(
                user_hash=pic_shared.split("/")[0],
                image_id=pic_shared.split("/")[1],
            ).exists()

            # Deleting c2 removes both pic_shared (now unreferenced) and pic_delete_only
            dele = api_client.put(
                f"/api/v1/comment/{c2.data['id']}?site=remark&url={url}",
                {"delete": True},
                format="json",
                HTTP_X_XSRF_TOKEN=xsrf,
            )
            assert dele.status_code == status.HTTP_200_OK
            assert UploadedImage.objects.filter(site=comment_site).count() == 0


class TestWordPressHTMLConverter:
    """Port of Remark42 migrator/wordpress_test.go comment_text HTML filter."""

    def test_wordpress_keeps_markdown_literal_and_autolinks(self):
        raw = "Keep *stars* and `backticks`.\nSecond line with https://example.com/a.\n\n<pre>https://example.com/in-pre</pre>"
        html = _wp_comment_html(raw)
        assert "<em>" not in html
        assert "*stars*" in html
        assert "`backticks`" in html
        assert "<br>" in html or "<br/>" in html
        assert 'href="https://example.com/a"' in html
        assert "<pre>https://example.com/in-pre</pre>" in html

    def test_wordpress_skips_overlong_url_autolink(self):
        long_url = "https://example.com/" + ("a" * 2005)
        html = _wp_comment_html(f"See {long_url}")
        assert "<a " not in html
        assert long_url in html

    @pytest.mark.django_db
    def test_import_wordpress_preserves_literal_markdown(self, comment_site):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:wp="http://wordpress.org/export/1.2/">
  <channel><wp:wxr_version>1.2</wp:wxr_version>
    <item><title>Post</title><link>https://example.com/wp-md</link>
      <wp:comment>
        <wp:comment_id>1</wp:comment_id><wp:comment_author>Alice</wp:comment_author>
        <wp:comment_date_gmt>2021-01-01 10:00:00</wp:comment_date_gmt>
        <wp:comment_content>Literal *not italic* and https://example.org/test</wp:comment_content>
        <wp:comment_approved>1</wp:comment_approved><wp:comment_type></wp:comment_type>
        <wp:comment_parent>0</wp:comment_parent>
      </wp:comment>
    </item>
  </channel>
</rss>"""
        assert import_wordpress(comment_site, xml) == 1
        c = PyRemark42Comment.objects.get(page__site=comment_site, external_id="1")
        assert "*not italic*" in c.comment
        assert "<em>" not in c.comment
        assert 'href="https://example.org/test"' in c.comment

"""Comprehensive tests for full Remark42 feature parity in pyremark42."""

from __future__ import annotations

import gzip
import json
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, patch

import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from rest_framework import status

from authentication.tokens import (
    make_email_login_token,
    make_email_subscribe_token,
    make_unsubscribe_token,
)
from comments.models import PyRemark42Comment, SiteUserStatus, UploadedImage
from comments.services.images import sign_proxy_params
from comments.services.migrator import URLMapper
from comments.services.title import extract_html_title, is_url_domain_allowed
from pages.models import Page

# Minimal valid 1x1 PNG bytes
PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.mark.django_db
class TestRSSFeeds:
    def test_post_site_and_reply_rss_feeds(
        self, api_client, comment_site, page, comment, reply_comment
    ):
        post_rss = api_client.get(f"/api/v1/rss/post?site=remark&url={page.url}")
        assert post_rss.status_code == status.HTTP_200_OK
        assert "application/xml" in post_rss["Content-Type"]
        root = ET.fromstring(post_rss.content)
        items = root.findall(".//item")
        assert len(items) == 2
        assert any(
            f"#remark42__comment-{reply_comment.id}" in (i.findtext("link") or "") for i in items
        )

        site_rss = api_client.get("/api/v1/rss/site?site=remark")
        assert site_rss.status_code == status.HTTP_200_OK
        assert len(ET.fromstring(site_rss.content).findall(".//item")) == 2

        reply_rss = api_client.get(
            f"/api/v1/rss/reply?site=remark&user={comment.effective_author_id}"
        )
        assert reply_rss.status_code == status.HTTP_200_OK
        reply_items = ET.fromstring(reply_rss.content).findall(".//item")
        assert len(reply_items) == 1
        assert ">" in (reply_items[0].findtext("title") or "")
        assert "<blockquote>" in (reply_items[0].findtext("description") or "")


@pytest.mark.django_db
class TestImagesProxyAndAvatars:
    def test_picture_upload_serve_etag_and_rejections(
        self, authenticated_api_client, anon_api_client, api_client, comment_site, tmp_path
    ):
        with override_settings(MEDIA_ROOT=tmp_path):
            # Anonymous rejected
            anon_file = SimpleUploadedFile("a.png", PNG_1X1, content_type="image/png")
            assert (
                anon_api_client.post("/api/v1/picture?site=remark", {"file": anon_file}).status_code
                == status.HTTP_403_FORBIDDEN
            )

            # SVG / HTML rejected
            bad_file = SimpleUploadedFile(
                "x.svg", b"<svg onload=alert(1)/>", content_type="image/svg+xml"
            )
            bad_resp = authenticated_api_client.post(
                "/api/v1/picture?site=remark", {"file": bad_file}
            )
            assert bad_resp.status_code == status.HTTP_400_BAD_REQUEST

            # Valid PNG uploaded
            good_file = SimpleUploadedFile("ok.png", PNG_1X1, content_type="image/png")
            ok = authenticated_api_client.post("/api/v1/picture?site=remark", {"file": good_file})
            assert ok.status_code == status.HTTP_200_OK
            pic_id = ok.data["id"]
            assert "/" in pic_id

            # Serve with defense headers + ETag 304
            served = api_client.get(f"/api/v1/picture/{pic_id}")
            assert served.status_code == status.HTTP_200_OK
            assert served["Content-Type"] == "image/png"
            assert "sandbox" in served["Content-Security-Policy"]
            assert served["X-Content-Type-Options"] == "nosniff"
            assert served["Content-Disposition"] == 'inline; filename="image"'
            etag = served["ETag"]

            not_mod = api_client.get(f"/api/v1/picture/{pic_id}", HTTP_IF_NONE_MATCH=etag)
            assert not_mod.status_code == status.HTTP_304_NOT_MODIFIED

    def test_image_proxy_signature_and_ssrf_guard(self, api_client):
        # Missing/bad signature rejected
        bad = api_client.get("/api/v1/img?src=aHR0cHM6Ly9leGFtcGxlLmNvbS9hLnBuZw==&sig=wrong")
        assert bad.status_code == status.HTTP_400_BAD_REQUEST

        # Private/loopback target rejected (SSRF guard)
        src_local, sig_local = sign_proxy_params("http://127.0.0.1/secret.png")
        ssrf = api_client.get(f"/api/v1/img?src={src_local}&sig={sig_local}")
        assert ssrf.status_code == status.HTTP_400_BAD_REQUEST

        # Public image proxied cleanly when upstream returns valid PNG
        src_pub, sig_pub = sign_proxy_params("https://cdn.example.com/pic.png")
        mock_resp = MagicMock(status_code=200)
        mock_resp.iter_content.return_value = [PNG_1X1]
        with (
            patch("comments.services.images.is_public_host", return_value=True),
            patch("comments.services.images.requests.get", return_value=mock_resp),
        ):
            ok = api_client.get(f"/api/v1/img?src={src_pub}&sig={sig_pub}")
        assert ok.status_code == status.HTTP_200_OK
        assert ok["Content-Type"] == "image/png"
        assert ok.content == PNG_1X1

    def test_avatar_identicon_and_etag(self, api_client):
        r1 = api_client.get("/avatar/abc123.image")
        assert r1.status_code == status.HTTP_200_OK
        assert r1["Content-Type"] == "image/svg+xml"
        assert b"<svg" in r1.content

        r2 = api_client.get("/api/v1/avatar/abc123.image", HTTP_IF_NONE_MATCH=r1["ETag"])
        assert r2.status_code == status.HTTP_304_NOT_MODIFIED


@pytest.mark.django_db
class TestGDPRAndAdminExtended:
    def test_userdata_export_and_deleteme_flow(
        self, authenticated_api_client, admin_api_client, comment_site, comment, tmp_path
    ):
        me = authenticated_api_client.get("/api/v1/user?site=remark").data
        SiteUserStatus.objects.create(
            site=comment_site, user_id=me["id"], email_subscription="reader@example.com"
        )
        with override_settings(MEDIA_ROOT=tmp_path):
            f = SimpleUploadedFile("u.png", PNG_1X1, content_type="image/png")
            authenticated_api_client.post("/api/v1/picture?site=remark", {"file": f})
            assert UploadedImage.objects.filter(user_id=me["id"]).count() == 1

            # Export user data
            exp = authenticated_api_client.get("/api/v1/userdata?site=remark")
            assert exp.status_code == status.HTTP_200_OK
            assert exp["Content-Type"] == "application/gzip"
            data = json.loads(gzip.decompress(exp.content).decode("utf-8"))
            assert data["info"]["id"] == me["id"]
            assert data["details"]["email"] == "reader@example.com"
            assert len(data["comments"]) == 1

            # Request deleteme token
            req = authenticated_api_client.post("/api/v1/deleteme?site=remark")
            assert req.status_code == status.HTTP_200_OK
            tkn = req.data["token"]
            assert "/web/deleteme.html" in req.data["link"]

            # Purpose isolation: deleteme token cannot be used as a session auth JWT
            from rest_framework.test import APIClient

            raw_client = APIClient()
            bad_auth = raw_client.get("/api/v1/user?site=remark", HTTP_X_JWT=tkn)
            assert bad_auth.status_code in (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN)

            # Regular user cannot approve deleteme
            denied = authenticated_api_client.get(f"/api/v1/admin/deleteme?site=remark&token={tkn}")
            assert denied.status_code == status.HTTP_403_FORBIDDEN

            # Admin approves deleteme -> hard-deletes comments, details & images
            approved = admin_api_client.get(f"/api/v1/admin/deleteme?site=remark&token={tkn}")
            assert approved.status_code == status.HTTP_200_OK
            comment.refresh_from_db()
            assert comment.is_deleted is True
            assert comment.author_id == "deleted"
            assert not SiteUserStatus.objects.filter(site=comment_site, user_id=me["id"]).exists()
            assert UploadedImage.objects.filter(user_id=me["id"]).count() == 0

    def test_admin_user_get_and_delete(self, admin_api_client, comment_site, comment):
        uid = comment.effective_author_id
        info = admin_api_client.get(f"/api/v1/admin/user/{uid}?site=remark")
        assert info.status_code == status.HTTP_200_OK
        assert info.data["id"] == uid

        deleted = admin_api_client.delete(f"/api/v1/admin/user/{uid}?site=remark")
        assert deleted.status_code == status.HTTP_200_OK
        comment.refresh_from_db()
        assert comment.is_deleted is True
        assert comment.author_id == "deleted"

    def test_admin_set_title_and_title_extractor(
        self, admin_api_client, comment_site, page, comment
    ):
        assert (
            extract_html_title("<html><head><title>Hello\n World</title></head></html>")
            == "Hello World"
        )
        assert is_url_domain_allowed("https://sub.example.com/a", ["example.com"]) is True
        assert is_url_domain_allowed("https://notexample.com/a", ["example.com"]) is False

        with patch("comments.api.gdpr_views.fetch_page_title", return_value="Fetched Page Title"):
            resp = admin_api_client.put(
                f"/api/v1/admin/title/{comment.id}?site=remark&url={page.url}"
            )
        assert resp.status_code == status.HTTP_200_OK
        comment.refresh_from_db()
        page.refresh_from_db()
        assert comment.post_title == "Fetched Page Title"
        assert page.title == "Fetched Page Title"


@pytest.mark.django_db
class TestEmailHTMLPages:
    def test_email_login_page_get_confirm_then_post_redeem(self, api_client, comment_site):
        tkn = make_email_login_token("alice@example.com", "Alice", "remark")

        # GET only renders confirm button and does NOT consume token
        get_resp = api_client.get(f"/email/login.html?tkn={tkn}")
        assert get_resp.status_code == status.HTTP_200_OK
        assert b"Sign In" in get_resp.content
        assert "JWT" not in get_resp.cookies

        # POST redeems token and sets auth cookies
        post_resp = api_client.post(f"/email/login.html?tkn={tkn}")
        assert post_resp.status_code == status.HTTP_200_OK
        assert post_resp.cookies["JWT"].value
        assert post_resp.cookies["XSRF-TOKEN"].value

        # Replay fails
        replay = api_client.post(f"/email/login.html?tkn={tkn}")
        assert replay.status_code == status.HTTP_403_FORBIDDEN

    def test_email_subscribe_and_unsubscribe_pages(self, api_client, comment_site):
        sub_tkn = make_email_subscribe_token("user_42", "sub@example.com", "remark")
        assert api_client.get(f"/email/subscribe.html?tkn={sub_tkn}").status_code == 200
        assert not SiteUserStatus.objects.filter(site=comment_site, user_id="user_42").exists()

        post_sub = api_client.post(f"/email/subscribe.html?tkn={sub_tkn}")
        assert post_sub.status_code == status.HTTP_200_OK
        st = SiteUserStatus.objects.get(site=comment_site, user_id="user_42")
        assert st.email_subscription == "sub@example.com"

        unsub_tkn = make_unsubscribe_token("user_42", "sub@example.com", "remark")
        unsub = api_client.get(f"/email/unsubscribe.html?site=remark&tkn={unsub_tkn}")
        assert unsub.status_code == status.HTTP_200_OK
        st.refresh_from_db()
        assert st.email_subscription == ""

        # Second unsubscribe returns 409
        again = api_client.get(f"/email/unsubscribe.html?site=remark&tkn={unsub_tkn}")
        assert again.status_code == status.HTTP_409_CONFLICT


@pytest.mark.django_db
class TestMigratorAndCLICommands:
    def test_native_export_import_roundtrip_and_site_mismatch(
        self, admin_api_client, comment_site, page, comment, reply_comment
    ):
        # Stream export
        stream_resp = admin_api_client.get("/api/v1/admin/export?site=remark&mode=stream")
        assert stream_resp.status_code == status.HTTP_200_OK
        ndjson = b"".join(stream_resp.streaming_content)
        lines = [ln for ln in ndjson.decode().splitlines() if ln.strip()]
        assert len(lines) == 3  # 1 header + 2 comments

        # Gzip file export
        file_resp = admin_api_client.get("/api/v1/admin/export?site=remark&mode=file")
        assert file_resp.status_code == status.HTTP_200_OK
        assert file_resp["Content-Type"] == "application/gzip"
        gz_backup = file_resp.content

        # Wipe and re-import via /admin/import (gzipped)
        PyRemark42Comment.objects.all().delete()
        imp = admin_api_client.post(
            "/api/v1/admin/import?site=remark&provider=native",
            data=gz_backup,
            content_type="application/octet-stream",
        )
        assert imp.status_code == status.HTTP_202_ACCEPTED
        assert PyRemark42Comment.objects.filter(page__site=comment_site).count() == 2

        # Verify wait endpoint
        wait = admin_api_client.get("/api/v1/admin/wait?site=remark")
        assert wait.status_code == status.HTTP_200_OK
        assert wait.data["status"] == "completed"

        # Site mismatch rejected before overwriting
        other_backup = ndjson.replace(b'"site": "remark"', b'"site": "other_site"')
        mismatch = admin_api_client.post(
            "/api/v1/admin/import?site=remark&provider=native",
            data=other_backup,
            content_type="application/octet-stream",
        )
        assert mismatch.status_code == status.HTTP_400_BAD_REQUEST

    def test_disqus_wordpress_commento_importers_and_form_upload(
        self, admin_api_client, comment_site
    ):
        disqus_xml = b"""<?xml version="1.0" encoding="utf-8"?>
        <disqus xmlns:dsq="http://disqus.com/disqus-internals">
          <thread dsq:id="t1">
            <link>https://example.com/dq</link><title>DQ Post</title><isDeleted>false</isDeleted>
          </thread>
          <post dsq:id="p1"><message>First post</message><createdAt>2025-01-01T10:00:00Z</createdAt>
            <isDeleted>false</isDeleted><isSpam>false</isSpam>
            <author><name>Bob</name><username>bob1</username></author><thread dsq:id="t1"/></post>
          <post dsq:id="p2"><message>Reply</message><createdAt>2025-01-01T11:00:00Z</createdAt>
            <isDeleted>false</isDeleted><isSpam>false</isSpam>
            <author><name>Sue</name></author><thread dsq:id="t1"/><parent dsq:id="p1"/></post>
        </disqus>"""
        f = SimpleUploadedFile("disqus.xml", disqus_xml, content_type="application/xml")
        r_dq = admin_api_client.post(
            "/api/v1/admin/import/form?site=remark&provider=disqus", {"file": f}
        )
        assert r_dq.status_code == status.HTTP_202_ACCEPTED
        assert PyRemark42Comment.objects.filter(page__site=comment_site).count() == 2
        child = PyRemark42Comment.objects.get(external_id="p2")
        parent = PyRemark42Comment.objects.get(external_id="p1")
        assert child.parent_id == parent.id

        wp_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:wp="http://wordpress.org/export/1.2/">
          <channel>
            <wp:wxr_version>1.2</wp:wxr_version>
            <item>
              <title>WP Post</title><link>https://example.com/wp</link>
              <wp:comment>
                <wp:comment_id>10</wp:comment_id><wp:comment_author>Alice</wp:comment_author>
                <wp:comment_date_gmt>2025-02-01 12:00:00</wp:comment_date_gmt>
                <wp:comment_content>Hello WP</wp:comment_content>
                <wp:comment_approved>1</wp:comment_approved><wp:comment_parent>0</wp:comment_parent>
                <wp:comment_type>comment</wp:comment_type>
              </wp:comment>
              <wp:comment>
                <wp:comment_id>11</wp:comment_id><wp:comment_author>Bot</wp:comment_author>
                <wp:comment_date_gmt>2025-02-01 12:05:00</wp:comment_date_gmt>
                <wp:comment_content>Ping</wp:comment_content>
                <wp:comment_approved>1</wp:comment_approved><wp:comment_parent>0</wp:comment_parent>
                <wp:comment_type>pingback</wp:comment_type>
              </wp:comment>
            </item>
          </channel>
        </rss>"""
        r_wp = admin_api_client.post(
            "/api/v1/admin/import?site=remark&provider=wordpress",
            data=wp_xml,
            content_type="application/xml",
        )
        assert r_wp.status_code == status.HTTP_202_ACCEPTED
        assert PyRemark42Comment.objects.filter(page__site=comment_site).count() == 1

        commento_json = json.dumps(
            {
                "commenters": [{"commenterHex": "hex1", "name": "Cara", "photo": ""}],
                "comments": [
                    {
                        "commentHex": "c1",
                        "domain": "example.com",
                        "url": "/cm-post",
                        "commenterHex": "hex1",
                        "markdown": "Hello **Commento**",
                        "parentHex": "root",
                        "state": "approved",
                        "creationDate": "2025-03-01T00:00:00Z",
                    }
                ],
            }
        ).encode()
        r_cm = admin_api_client.post(
            "/api/v1/admin/import?site=remark&provider=commento",
            data=commento_json,
            content_type="application/json",
        )
        assert r_cm.status_code == status.HTTP_202_ACCEPTED
        c = PyRemark42Comment.objects.get(external_id="c1")
        assert "<strong>Commento</strong>" in c.comment

    def test_url_remap_and_management_commands(
        self, admin_api_client, comment_site, page, comment, tmp_path
    ):
        mapper = URLMapper(
            "https://old.example.com/* https://new.example.com/*\nhttps://old.example.com/x https://exact.example.com/y"
        )
        assert mapper.map_url("https://old.example.com/a/b") == "https://new.example.com/a/b"
        assert mapper.map_url("https://old.example.com/x") == "https://exact.example.com/y"

        remap_resp = admin_api_client.post(
            "/api/v1/admin/remap?site=remark",
            data=b"https://example.com/* https://blog.example.com/*\n",
            content_type="text/plain",
        )
        assert remap_resp.status_code == status.HTTP_202_ACCEPTED
        page.refresh_from_db()
        assert page.url == "https://blog.example.com/test-article"

        # Management commands round-trip
        backup_file = tmp_path / "backup.json.gz"
        rules_file = tmp_path / "rules.txt"
        rules_file.write_text("https://blog.example.com/* https://final.example.com/*\n")

        call_command("remark42_backup", site="remark", output=str(backup_file))
        assert backup_file.is_file()

        PyRemark42Comment.objects.all().delete()
        call_command("remark42_restore", site="remark", input=str(backup_file), provider="native")
        assert PyRemark42Comment.objects.filter(page__site=comment_site).count() == 1

        call_command("remark42_remap", site="remark", rules=str(rules_file))
        assert Page.objects.filter(
            site=comment_site, url="https://final.example.com/test-article"
        ).exists()


@pytest.mark.django_db
class TestNotificationsSecurityAndThrottling:
    def test_reply_email_and_admin_notifications(
        self, authenticated_api_client, another_api_client, comment_site, page, comment
    ):
        comment_site.admin_email = "owner@example.com"
        comment_site.notify_admin_email = True
        comment_site.notify_webhook_url = "https://hooks.example.com/notify"
        comment_site.notify_slack_webhook_url = "https://hooks.slack.com/services/T/B/X"
        comment_site.save()

        SiteUserStatus.objects.create(
            site=comment_site,
            user_id=comment.effective_author_id,
            email_subscription="author@example.com",
        )

        mail.outbox.clear()
        with patch("comments.notifications.requests.post") as mock_post:
            mock_post.return_value = MagicMock(ok=True)
            resp = another_api_client.post(
                "/api/v1/comment?site=remark",
                {
                    "text": "Nice post!",
                    "pid": str(comment.id),
                    "locator": {"site": "remark", "url": page.url},
                },
                format="json",
            )
            assert resp.status_code == status.HTTP_201_CREATED
            assert mock_post.call_count == 2  # webhook + slack

        recipients = [m.to[0] for m in mail.outbox]
        assert "owner@example.com" in recipients
        assert "author@example.com" in recipients
        reply_mail = next(m for m in mail.outbox if m.to == ["author@example.com"])
        assert "/email/unsubscribe.html" in reply_mail.body

    def test_security_middleware_and_web_redirect(self, api_client, comment_site):
        # Security headers & strict API CSP
        cfg = api_client.get("/api/v1/config?site=remark")
        assert cfg["X-Content-Type-Options"] == "nosniff"
        assert cfg["Referrer-Policy"] == "strict-origin-when-cross-origin"
        assert cfg["App-Name"] == "pyremark42"
        assert "sandbox" in cfg["Content-Security-Policy"]

        # rejectEmbedded blocks /auth/* as image
        emb = api_client.get("/auth/logout", HTTP_SEC_FETCH_DEST="image")
        assert emb.status_code == status.HTTP_403_FORBIDDEN

        # rejectCrossSiteBasicAuth blocks cross-site Basic auth on /api/v1/
        basic = api_client.get(
            "/api/v1/config?site=remark",
            HTTP_AUTHORIZATION="Basic dXNlcjpwYXNz",
            HTTP_SEC_FETCH_SITE="cross-site",
        )
        assert basic.status_code == status.HTTP_403_FORBIDDEN

        # /web redirects 301 to /web/ and last-comments.js is served
        redir = api_client.get("/web")
        assert redir.status_code == status.HTTP_301_MOVED_PERMANENTLY
        assert redir["Location"] == "/web/"

        lc = api_client.get("/web/last-comments.js")
        assert lc.status_code == status.HTTP_200_OK
        assert "javascript" in lc["Content-Type"]

    def test_throttling_enforced_when_enabled(self, api_client, comment_site):
        from django.core.cache import cache

        cache.clear()
        with override_settings(
            PYREMARK42_ENABLE_THROTTLING=True,
            REST_FRAMEWORK={
                "DEFAULT_AUTHENTICATION_CLASSES": [
                    "authentication.drf_auth.Remark42JWTAuthentication",
                    "rest_framework.authentication.SessionAuthentication",
                ],
                "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
                "URL_FORMAT_OVERRIDE": None,
                "DEFAULT_THROTTLE_RATES": {
                    "remark42_open": "2/min",
                    "remark42_update": "2/min",
                    "remark42_auth": "2/min",
                    "remark42_admin": "2/min",
                },
            },
        ):
            assert api_client.get("/api/v1/id/999?site=remark").status_code == 400
            assert api_client.get("/api/v1/id/999?site=remark").status_code == 400
            assert api_client.get("/api/v1/id/999?site=remark").status_code == 429

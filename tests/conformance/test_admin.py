"""Conformance tests ported from remark42/backend/app/rest/api/admin_test.go."""

from __future__ import annotations

import datetime
import gzip
from unittest.mock import patch

import pytest
from django.utils import timezone
from rest_framework import status

from authentication.tokens import Remark42User, make_deleteme_token
from comments.models import PyRemark42Comment, SiteUserStatus
from pages.models import Page
from sites_app.models import CommentSite


@pytest.mark.django_db
class TestAdminConformance:
    """Port of admin_test.go."""

    def test_admin_delete_updates_last_count_and_counts(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/adm-del"
        id1 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "c1", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "c2", "locator": {"site": "remark", "url": url}},
            format="json",
        )

        # Non-admin rejected
        assert (
            authenticated_api_client.delete(
                f"/api/v1/admin/comment/{id1}?site=remark&url={url}"
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            api_client.delete(f"/api/v1/admin/comment/{id1}?site=remark&url={url}").status_code
            == status.HTTP_401_UNAUTHORIZED
        )

        assert (
            admin_api_client.delete(
                f"/api/v1/admin/comment/{id1}?site=remark&url={url}"
            ).status_code
            == status.HTTP_200_OK
        )

        by_id = api_client.get(f"/api/v1/id/{id1}?site=remark&url={url}").data
        assert by_id["delete"] is True and by_id["text"] == ""
        assert len(api_client.get("/api/v1/last/2?site=remark").data) == 1
        assert api_client.get(f"/api/v1/count?site=remark&url={url}").data["count"] == 1
        counts = api_client.post(
            "/api/v1/counts?site=remark", [url, "https://radio-t.com/other"], format="json"
        ).data
        assert counts == [
            {"url": url, "count": 1},
            {"url": "https://radio-t.com/other", "count": 0},
        ]

    def test_admin_title_kept_when_page_fails(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://example.com/post1"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "hi", "title": "Original Title", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        with patch("comments.api.gdpr_views.fetch_page_title", side_effect=ValueError("500 error")):
            fail = admin_api_client.put(f"/api/v1/admin/title/{cid}?site=remark&url={url}")
        assert fail.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR

        still = api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data
        assert still["title"] == "Original Title"

    def test_admin_pin_and_unpin(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/pin"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "pinnable", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        assert (
            admin_api_client.put(f"/api/v1/admin/pin/{cid}?site=remark&url={url}&pin=1").status_code
            == status.HTTP_200_OK
        )
        assert api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data["pin"] is True

        assert (
            admin_api_client.put(
                f"/api/v1/admin/pin/{cid}?site=remark&url={url}&pin=-1"
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data.get("pin", False)
            is False
        )

    @pytest.mark.parametrize(
        "query",
        [
            "block=1&ttl=7d",
            "block=1&ttl=week",
            "block=1&ttl=-1h",
            "block=0&ttl=7d",
        ],
    )
    def test_admin_block_rejects_bad_ttl(
        self, authenticated_api_client, admin_api_client, comment_site, query
    ):
        url = "https://radio-t.com/bad-ttl"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "kept text", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        uid = authenticated_api_client.get("/api/v1/user?site=remark").data["id"]

        resp = admin_api_client.put(f"/api/v1/admin/user/{uid}?site=remark&{query}")
        assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert "invalid ttl" in resp.data["details"]

        c = PyRemark42Comment.objects.get(pk=int(cid))
        assert c.is_deleted is False
        assert "kept text" in c.comment

    @pytest.mark.parametrize(
        ("query", "is_permanent"),
        [
            ("block=1&ttl=43200m", False),
            ("block=1&ttl=10080m", False),
            ("block=1&ttl=1440m", False),
            ("block=1&ttl=168h", False),
            ("block=1", True),
            ("block=1&ttl=undefined", True),
            ("block=1&ttl=0", True),
        ],
    )
    def test_admin_block_accepted_ttls(
        self, authenticated_api_client, admin_api_client, comment_site, query, is_permanent
    ):
        url = "https://radio-t.com/good-ttl"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "some text", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        uid = authenticated_api_client.get("/api/v1/user?site=remark").data["id"]

        resp = admin_api_client.put(f"/api/v1/admin/user/{uid}?site=remark&{query}")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["block"] is True

        blocked_list = admin_api_client.get("/api/v1/admin/blocked?site=remark").data
        assert any(u["id"] == uid for u in blocked_list)

        c = PyRemark42Comment.objects.get(pk=int(cid))
        if is_permanent:
            assert c.is_deleted is True
        else:
            assert c.is_deleted is False
            assert "some text" in c.comment

    def test_admin_readonly_no_comments_and_with_age(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        # Set read-only on a post with 0 comments
        empty_url = "https://radio-t.com/empty-ro"
        assert (
            api_client.put(f"/api/v1/admin/readonly?site=remark&url={empty_url}&ro=1").status_code
            == status.HTTP_401_UNAUTHORIZED
        )
        assert (
            admin_api_client.put(
                f"/api/v1/admin/readonly?site=remark&url={empty_url}&ro=1"
            ).status_code
            == status.HTTP_200_OK
        )
        for fmt in ("tree", "plain"):
            r = api_client.get(f"/api/v1/find?site=remark&url={empty_url}&format={fmt}")
            assert r.data["comments"] == []
            assert r.data["info"]["read_only"] is True

        # Post read-only by age refuses ro=0
        comment_site.auto_close_days = 10
        comment_site.save(update_fields=["auto_close_days"])
        aged_url = "https://radio-t.com/aged-ro"
        authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "old", "locator": {"site": "remark", "url": aged_url}},
            format="json",
        )
        page = Page.objects.get(site=comment_site, url=aged_url)
        page.first_comment_at = timezone.now() - datetime.timedelta(days=30)
        page.save(update_fields=["first_comment_at"])

        assert (
            admin_api_client.put(
                f"/api/v1/admin/readonly?site=remark&url={aged_url}&ro=0"
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )

    def test_admin_verify_and_unverify(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/verify"
        authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "hi", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        uid = authenticated_api_client.get("/api/v1/user?site=remark").data["id"]

        assert (
            admin_api_client.put(f"/api/v1/admin/verify/{uid}?site=remark&verified=1").status_code
            == status.HTTP_200_OK
        )
        found = api_client.get(f"/api/v1/find?site=remark&url={url}").data["comments"]
        assert found[0]["user"]["verified"] is True

        assert (
            admin_api_client.put(f"/api/v1/admin/verify/{uid}?site=remark&verified=0").status_code
            == status.HTTP_200_OK
        )
        found = api_client.get(f"/api/v1/find?site=remark&url={url}").data["comments"]
        assert found[0]["user"].get("verified", False) is False

    def test_admin_export_auth_and_deleteme_expired_or_wrong_site(
        self, api_client, authenticated_api_client, admin_api_client, comment_site, comment
    ):
        # Export enforces admin auth
        assert api_client.get("/api/v1/admin/export?site=remark&mode=file").status_code == 401
        assert (
            authenticated_api_client.get("/api/v1/admin/export?site=remark&mode=file").status_code
            == 403
        )
        exp = admin_api_client.get("/api/v1/admin/export?site=remark&mode=file")
        assert exp.status_code == status.HTTP_200_OK
        assert exp["Content-Type"] == "application/gzip"
        body = gzip.decompress(exp.content).decode()
        assert body.count("\n") == 2  # header + 1 comment

        # Expired deleteme token -> 403 and deletes nothing
        uid = comment.effective_author_id
        expired_tkn = make_deleteme_token(Remark42User(id=uid, name="Test"), "remark", ttl=-60)
        r_exp = admin_api_client.get(f"/api/v1/admin/deleteme?site=remark&token={expired_tkn}")
        assert r_exp.status_code == status.HTTP_403_FORBIDDEN
        comment.refresh_from_db()
        assert comment.is_deleted is False

        # Wrong-site deleteme token -> 403 and deletes nothing
        CommentSite.objects.create(
            name="Other",
            domain="other.example.com",
            site_id="other_site",
            api_key="other_site",
        )
        other_tkn = make_deleteme_token(Remark42User(id=uid, name="Test"), "other_site")
        r_other = admin_api_client.get(f"/api/v1/admin/deleteme?site=remark&token={other_tkn}")
        assert r_other.status_code == status.HTTP_403_FORBIDDEN
        comment.refresh_from_db()
        assert comment.is_deleted is False
        assert not SiteUserStatus.objects.filter(site=comment_site, user_id=uid).exists()

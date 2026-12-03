"""Integration tests for the exact Remark42 REST API, Admin API, and /web asset server."""

import datetime

import pytest
from django.utils import timezone
from rest_framework import status

from comments.models import PyRemark42Comment, SiteUserStatus
from comments.services import errors


@pytest.mark.django_db
class TestPublicEndpoints:
    def test_ping_and_robots(self, api_client):
        ping = api_client.get("/ping")
        assert ping.status_code == status.HTTP_200_OK
        assert ping.content == b"pong"

        robots = api_client.get("/robots.txt")
        assert robots.status_code == status.HTTP_200_OK
        assert b"Disallow: /auth/" in robots.content
        assert b"Allow: /api/v1/find" in robots.content

    def test_config_endpoint(self, api_client, comment_site, admin_user):
        resp = api_client.get("/api/v1/config?site=remark")
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["edit_duration"] == 300
        assert resp.data["max_comment_size"] == 4096
        assert resp.data["low_score"] == -5
        assert resp.data["critical_score"] == -10
        assert "email" in resp.data["auth_providers"]
        assert "anonymous" in resp.data["auth_providers"]
        assert any(a.startswith("admin_") for a in resp.data["admins"])

    def test_config_unknown_site(self, api_client):
        resp = api_client.get("/api/v1/config?site=doesnotexist")
        assert resp.status_code == status.HTTP_400_BAD_REQUEST
        assert resp.data["code"] == errors.ERR_SITE_NOT_FOUND

    def test_find_tree_and_plain_and_sort(
        self, api_client, comment_site, page, comment, reply_comment
    ):
        tree_resp = api_client.get(
            f"/api/v1/find?site=remark&url={page.url}&format=tree&sort=-active"
        )
        assert tree_resp.status_code == status.HTTP_200_OK
        assert len(tree_resp.data["comments"]) == 1
        assert tree_resp.data["comments"][0]["comment"]["id"] == str(comment.id)
        assert tree_resp.data["comments"][0]["replies"][0]["comment"]["id"] == str(reply_comment.id)
        assert tree_resp.data["info"]["count"] == 2

        plain_resp = api_client.get(
            f"/api/v1/find?site=remark&url={page.url}&format=plain&sort=+time"
        )
        assert plain_resp.status_code == status.HTTP_200_OK
        assert [c["id"] for c in plain_resp.data["comments"]] == [
            str(comment.id),
            str(reply_comment.id),
        ]

        user_view = api_client.get(
            f"/api/v1/find?site=remark&url={page.url}&format=plain&view=user"
        )
        assert user_view.status_code == status.HTTP_200_OK
        assert set(user_view.data["comments"][0].keys()) == {"id", "user"}

    def test_id_comments_last_count_counts_list_info(
        self, api_client, comment_site, page, comment, reply_comment
    ):
        by_id = api_client.get(f"/api/v1/id/{comment.id}?site=remark&url={page.url}")
        assert by_id.status_code == status.HTTP_200_OK
        assert by_id.data["id"] == str(comment.id)

        user_comments = api_client.get(
            f"/api/v1/comments?site=remark&user={comment.effective_author_id}&limit=10&skip=0"
        )
        assert user_comments.status_code == status.HTTP_200_OK
        assert user_comments.data["count"] == 1

        last = api_client.get("/api/v1/last/5?site=remark")
        assert last.status_code == status.HTTP_200_OK
        assert len(last.data) == 2

        cnt = api_client.get(f"/api/v1/count?site=remark&url={page.url}")
        assert cnt.status_code == status.HTTP_200_OK
        assert cnt.data["count"] == 2

        counts = api_client.post(
            "/api/v1/counts?site=remark",
            [page.url, "https://example.com/nonexistent"],
            format="json",
        )
        assert counts.status_code == status.HTTP_200_OK
        assert counts.data == [
            {"url": page.url, "count": 2},
            {"url": "https://example.com/nonexistent", "count": 0},
        ]

        lst = api_client.get("/api/v1/list?site=remark")
        assert lst.status_code == status.HTTP_200_OK
        assert len(lst.data) == 1

        info = api_client.get(f"/api/v1/info?site=remark&url={page.url}")
        assert info.status_code == status.HTTP_200_OK
        assert info.data["count"] == 2


@pytest.mark.django_db
class TestCommentLifecycle:
    def test_preview_markdown_and_sanitization(self, authenticated_api_client, comment_site):
        resp = authenticated_api_client.post(
            "/api/v1/preview?site=remark",
            {"text": "Hello **bold** <script>evil()</script> [ok](https://example.com)"},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        assert "text/html" in resp["Content-Type"]
        body = resp.content.decode()
        assert "<strong>bold</strong>" in body
        assert "<script>" not in body
        assert 'rel="nofollow ugc"' in body

    def test_create_comment_and_multilevel_replies(self, authenticated_api_client, comment_site):
        url = "https://example.com/new-post"
        c1 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {
                "text": "Root **comment**",
                "title": "My Post",
                "locator": {"site": "remark", "url": url},
            },
            format="json",
        )
        assert c1.status_code == status.HTTP_201_CREATED
        assert "<strong>comment</strong>" in c1.data["text"]
        assert c1.data["orig"] == "Root **comment**"
        assert c1.data["pid"] == ""

        c2 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Level 1", "pid": c1.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert c2.status_code == status.HTTP_201_CREATED
        assert c2.data["pid"] == c1.data["id"]

        c3 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Level 2", "pid": c2.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert c3.status_code == status.HTTP_201_CREATED

        c4 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Level 3", "pid": c3.data["id"], "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert c4.status_code == status.HTTP_201_CREATED

        # Verify full 4-level tree returned by /api/v1/find
        tree = authenticated_api_client.get(f"/api/v1/find?site=remark&url={url}&format=tree")
        assert tree.status_code == status.HTTP_200_OK
        node1 = tree.data["comments"][0]
        node2 = node1["replies"][0]
        node3 = node2["replies"][0]
        node4 = node3["replies"][0]
        assert node4["comment"]["id"] == c4.data["id"]

    def test_restricted_words_and_relative_links_rejected(
        self, authenticated_api_client, comment_site, page
    ):
        comment_site.restricted_words = ["forbidden*", "spam"]
        comment_site.save()

        rw = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Hello forbiddenword", "locator": {"site": "remark", "url": page.url}},
            format="json",
        )
        assert rw.status_code == status.HTTP_400_BAD_REQUEST
        assert rw.data["code"] == errors.ERR_COMMENT_RESTRICT_WORDS

        rel = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Bad [link](/local/path)", "locator": {"site": "remark", "url": page.url}},
            format="json",
        )
        assert rel.status_code == status.HTTP_400_BAD_REQUEST
        assert rel.data["code"] == errors.ERR_COMMENT_VALIDATION

    def test_readonly_and_blocked_user_rejected(
        self, authenticated_api_client, comment_site, page_closed, page, user
    ):
        ro = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Nope", "locator": {"site": "remark", "url": page_closed.url}},
            format="json",
        )
        assert ro.status_code == status.HTTP_403_FORBIDDEN
        assert ro.data["code"] == errors.ERR_READ_ONLY

        me = authenticated_api_client.get("/api/v1/user?site=remark").data
        SiteUserStatus.objects.create(site=comment_site, user_id=me["id"], is_blocked=True)

        blk = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Blocked", "locator": {"site": "remark", "url": page.url}},
            format="json",
        )
        assert blk.status_code == status.HTTP_403_FORBIDDEN
        assert blk.data["code"] == errors.ERR_USER_BLOCKED

    def test_edit_window_reply_block_and_self_delete(
        self, authenticated_api_client, another_api_client, comment_site, page, comment
    ):
        # Edit within edit_duration succeeds
        edited = authenticated_api_client.put(
            f"/api/v1/comment/{comment.id}?site=remark&url={page.url}",
            {"text": "Updated *markdown*", "summary": "typo fix"},
            format="json",
        )
        assert edited.status_code == status.HTTP_200_OK
        assert "<em>markdown</em>" in edited.data["text"]
        assert edited.data["edit"]["summary"] == "typo fix"

        # Another user cannot edit
        other = another_api_client.put(
            f"/api/v1/comment/{comment.id}?site=remark&url={page.url}",
            {"text": "Hijack"},
            format="json",
        )
        assert other.status_code == status.HTTP_403_FORBIDDEN

        # Once a reply exists, parent cannot be edited
        another_api_client.post(
            "/api/v1/comment?site=remark",
            {
                "text": "Reply!",
                "pid": str(comment.id),
                "locator": {"site": "remark", "url": page.url},
            },
            format="json",
        )
        blocked_edit = authenticated_api_client.put(
            f"/api/v1/comment/{comment.id}?site=remark&url={page.url}",
            {"text": "Edit after reply"},
            format="json",
        )
        assert blocked_edit.status_code == status.HTTP_400_BAD_REQUEST
        assert blocked_edit.data["code"] == errors.ERR_COMMENT_EDIT_CHANGED

        # Expired edit window
        c2 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Old comment", "locator": {"site": "remark", "url": page.url}},
            format="json",
        )
        obj = PyRemark42Comment.objects.get(id=int(c2.data["id"]))
        obj.submit_date = timezone.now() - datetime.timedelta(minutes=10)
        obj.save(update_fields=["submit_date"])

        expired = authenticated_api_client.put(
            f"/api/v1/comment/{obj.id}?site=remark&url={page.url}",
            {"text": "Too late"},
            format="json",
        )
        assert expired.status_code == status.HTTP_400_BAD_REQUEST
        assert expired.data["code"] == errors.ERR_COMMENT_EDIT_EXPIRED

        # Fresh self-delete works
        c3 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "Delete me", "locator": {"site": "remark", "url": page.url}},
            format="json",
        )
        deleted = authenticated_api_client.put(
            f"/api/v1/comment/{c3.data['id']}?site=remark&url={page.url}",
            {"delete": True},
            format="json",
        )
        assert deleted.status_code == status.HTTP_200_OK
        assert deleted.data["delete"] is True


@pytest.mark.django_db
class TestVotingAndAdminEndpoints:
    def test_vote_endpoint_and_anon_vote_gate(
        self,
        another_api_client,
        anon_api_client,
        authenticated_api_client,
        comment_site,
        page,
        comment,
    ):
        # Anonymous vote denied when anon_vote=False
        anon_denied = anon_api_client.put(
            f"/api/v1/vote/{comment.id}?site=remark&url={page.url}&vote=1"
        )
        assert anon_denied.status_code == status.HTTP_403_FORBIDDEN

        # Self-vote denied
        self_vote = authenticated_api_client.put(
            f"/api/v1/vote/{comment.id}?site=remark&url={page.url}&vote=1"
        )
        assert self_vote.status_code == status.HTTP_400_BAD_REQUEST
        assert self_vote.data["code"] == errors.ERR_VOTE_SELF

        # Upvote succeeds
        up = another_api_client.put(f"/api/v1/vote/{comment.id}?site=remark&url={page.url}&vote=1")
        assert up.status_code == status.HTTP_200_OK
        assert up.data == {"id": str(comment.id), "score": 1}

        # /find reflects viewer's vote
        found = another_api_client.get(f"/api/v1/find?site=remark&url={page.url}&format=plain")
        assert found.data["comments"][0]["vote"] == 1

        # Downvote cancels upvote back to 0
        cancel = another_api_client.put(
            f"/api/v1/vote/{comment.id}?site=remark&url={page.url}&vote=-1"
        )
        assert cancel.status_code == status.HTTP_200_OK
        assert cancel.data["score"] == 0

    def test_admin_endpoints(
        self, admin_api_client, authenticated_api_client, comment_site, page, comment
    ):
        # Non-admin denied
        denied = authenticated_api_client.put(
            f"/api/v1/admin/pin/{comment.id}?site=remark&url={page.url}&pin=1"
        )
        assert denied.status_code == status.HTTP_403_FORBIDDEN

        # Pin
        pin = admin_api_client.put(
            f"/api/v1/admin/pin/{comment.id}?site=remark&url={page.url}&pin=1"
        )
        assert pin.status_code == status.HTTP_200_OK
        assert pin.data["pin"] is True

        # Verify user
        ver = admin_api_client.put(
            f"/api/v1/admin/verify/{comment.effective_author_id}?site=remark&verified=1"
        )
        assert ver.status_code == status.HTTP_200_OK
        assert ver.data["verified"] is True

        # Read-only toggle
        ro = admin_api_client.put(f"/api/v1/admin/readonly?site=remark&url={page.url}&ro=1")
        assert ro.status_code == status.HTTP_200_OK
        assert ro.data["read-only"] is True

        # Temporary block + blocked list
        blk = admin_api_client.put(
            f"/api/v1/admin/user/{comment.effective_author_id}?site=remark&block=1&ttl=24h"
        )
        assert blk.status_code == status.HTTP_200_OK
        blocked_list = admin_api_client.get("/api/v1/admin/blocked?site=remark")
        assert len(blocked_list.data) == 1
        assert blocked_list.data[0]["id"] == comment.effective_author_id

        # Admin delete comment
        rm = admin_api_client.delete(
            f"/api/v1/admin/comment/{comment.id}?site=remark&url={page.url}"
        )
        assert rm.status_code == status.HTTP_200_OK
        comment.refresh_from_db()
        assert comment.is_deleted is True


@pytest.mark.django_db
class TestWebFrontendServing:
    def test_web_assets_and_template_substitution(self, api_client, comment_site):
        iframe = api_client.get("/web/iframe.html")
        assert iframe.status_code == status.HTTP_200_OK
        assert "X-Frame-Options" not in iframe

        embed = api_client.get("/web/embed.js")
        assert embed.status_code == status.HTTP_200_OK
        assert "javascript" in embed["Content-Type"]

        # counter.js falls back to Remark42's counter.mjs and substitutes {% REMARK_URL %}
        counter = api_client.get("/web/counter.js")
        assert counter.status_code == status.HTTP_200_OK
        assert b"{% REMARK_URL %}" not in counter.content
        assert b"http://testserver" in counter.content

        # Locale catalogue served directly from Remark42 webassets
        locale = api_client.get("/web/en.json")
        assert locale.status_code == status.HTTP_200_OK

        # Path traversal blocked
        bad = api_client.get("/web/../../manage.py")
        assert bad.status_code == status.HTTP_404_NOT_FOUND

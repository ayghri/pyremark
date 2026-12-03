"""Conformance tests ported from remark42/backend/app/rest/api/rest_public_test.go."""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone
from rest_framework import status

from comments.models import PyRemark42Comment
from pages.models import Page


@pytest.mark.django_db
class TestRestPublicConformance:
    """Port of rest_public_test.go."""

    def test_ping_endpoints_and_headers(self, api_client):
        for path in ("/ping", "/api/v1/ping"):
            resp = api_client.get(path)
            assert resp.status_code == status.HTTP_200_OK
            assert resp.content == b"pong"
            assert resp["App-Name"] == "pyremark42"

    def test_preview_markdown_code_and_fancy_quotes(self, authenticated_api_client, comment_site):
        # Basic markdown
        r = authenticated_api_client.post(
            "/api/v1/preview?site=remark",
            {"text": "test 123", "locator": {"url": "https://radio-t.com/blah1", "site": "remark"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK
        assert "<p>test 123</p>" in r.content.decode()

        # Invalid JSON body -> 400
        bad = authenticated_api_client.post(
            "/api/v1/preview?site=remark", data=b"bad", content_type="application/json"
        )
        assert bad.status_code == status.HTTP_400_BAD_REQUEST

        # Fenced code with heading
        code_md = "# h1\n\n```python\ndef f(x):\n    return x + 1\n```\n"
        rc = authenticated_api_client.post(
            "/api/v1/preview?site=remark",
            {"text": code_md, "locator": {"url": "https://radio-t.com/blah1", "site": "remark"}},
            format="json",
        )
        assert rc.status_code == status.HTTP_200_OK
        body = rc.content.decode()
        assert "<h1>h1</h1>" in body
        assert "chroma" in body

        # Fancy quotes on vs off
        comment_site.disable_fancy_text_formatting = False
        comment_site.save(update_fields=["disable_fancy_text_formatting"])
        r_fancy = authenticated_api_client.post(
            "/api/v1/preview?site=remark",
            {
                "text": '"quoted" text',
                "locator": {"url": "https://radio-t.com/blah1", "site": "remark"},
            },
            format="json",
        )
        assert r_fancy.status_code == status.HTTP_200_OK
        assert "quoted" in r_fancy.content.decode()

        comment_site.disable_fancy_text_formatting = True
        comment_site.save(update_fields=["disable_fancy_text_formatting"])
        r_plain = authenticated_api_client.post(
            "/api/v1/preview?site=remark",
            {
                "text": '"quoted" text',
                "locator": {"url": "https://radio-t.com/blah1", "site": "remark"},
            },
            format="json",
        )
        assert r_plain.status_code == status.HTTP_200_OK
        assert "&ldquo;" not in r_plain.content.decode()

    def test_find_plain_tree_sort_and_view_user(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/blah1"
        empty = api_client.get(f"/api/v1/find?site=remark&url={url}")
        assert empty.status_code == status.HTTP_200_OK
        assert empty.data["comments"] == []

        r1 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "test test #1", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert r1.status_code == status.HTTP_201_CREATED
        id1 = r1.data["id"]

        r2 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "test test #2", "pid": id1, "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert r2.status_code == status.HTTP_201_CREATED
        id2 = r2.data["id"]
        assert id1 != id2

        # +time sort
        asc = api_client.get(f"/api/v1/find?site=remark&url={url}&sort=+time")
        assert asc.status_code == status.HTTP_200_OK
        assert [c["id"] for c in asc.data["comments"]] == [id1, id2]
        assert asc.data["info"]["count"] == 2
        assert asc.data["info"]["url"] == url
        assert asc.data["info"].get("read_only", False) is False

        # -time sort
        desc = api_client.get(f"/api/v1/find?site=remark&url={url}&sort=-time")
        assert [c["id"] for c in desc.data["comments"]] == [id2, id1]

        # tree format
        tree = api_client.get(f"/api/v1/find?site=remark&url={url}&format=tree")
        assert tree.status_code == status.HTTP_200_OK
        assert len(tree.data["comments"]) == 1
        assert len(tree.data["comments"][0]["replies"]) == 1
        assert tree.data["info"]["count"] == 2

        # view=user returns user metadata without comment text and hides deleted comments
        uv = api_client.get(f"/api/v1/find?site=remark&url={url}&sort=+time&view=user")
        assert len(uv.data["comments"]) == 2
        assert "text" not in uv.data["comments"][0]
        assert uv.data["comments"][0]["id"] == id1

        admin_api_client.delete(f"/api/v1/admin/comment/{id1}?site=remark&url={url}")
        uv_after = api_client.get(f"/api/v1/find?site=remark&url={url}&sort=+time&view=user")
        assert [c["id"] for c in uv_after.data["comments"]] == [id2]

    def test_find_read_only_by_age_and_flag(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        comment_site.auto_close_days = 10
        comment_site.save(update_fields=["auto_close_days"])

        fresh_url = "https://radio-t.com/fresh-post"
        old_url = "https://radio-t.com/old-post"

        r_fresh = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "fresh", "locator": {"site": "remark", "url": fresh_url}},
            format="json",
        )
        r_old = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "old", "locator": {"site": "remark", "url": old_url}},
            format="json",
        )
        # Age the old page's first_comment_at beyond 10 days
        old_page = Page.objects.get(site=comment_site, url=old_url)
        old_ts = timezone.now() - datetime.timedelta(days=15)
        old_page.first_comment_at = old_ts
        old_page.save(update_fields=["first_comment_at"])
        PyRemark42Comment.objects.filter(pk=int(r_old.data["id"])).update(submit_date=old_ts)

        fresh_tree = api_client.get(f"/api/v1/find?site=remark&url={fresh_url}&format=tree")
        assert fresh_tree.data["info"].get("read_only", False) is False

        old_tree = api_client.get(f"/api/v1/find?site=remark&url={old_url}&format=tree")
        assert old_tree.data["info"]["read_only"] is True

        # Admin explicitly marks fresh post read-only
        ro = admin_api_client.put(f"/api/v1/admin/readonly?site=remark&url={fresh_url}&ro=1")
        assert ro.status_code == status.HTTP_200_OK
        fresh_after = api_client.get(f"/api/v1/find?site=remark&url={fresh_url}&format=tree")
        assert fresh_after.data["info"]["read_only"] is True
        assert r_fresh.status_code == status.HTTP_201_CREATED

    def test_find_lists_pinned_comments_only_on_paginated_first_page(
        self, api_client, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/pinned-post"
        ids = []
        for i in range(4):
            r = authenticated_api_client.post(
                "/api/v1/comment?site=remark",
                {"text": f"comment {i}", "locator": {"site": "remark", "url": url}},
                format="json",
            )
            assert r.status_code == status.HTTP_201_CREATED
            ids.append(r.data["id"])

        reply = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "reply", "pid": ids[3], "locator": {"site": "remark", "url": url}},
            format="json",
        )
        reply_id = reply.data["id"]

        admin_api_client.put(f"/api/v1/admin/pin/{reply_id}?site=remark&url={url}&pin=1")
        admin_api_client.put(f"/api/v1/admin/pin/{ids[0]}?site=remark&url={url}&pin=1")
        admin_api_client.put(f"/api/v1/admin/pin/{ids[1]}?site=remark&url={url}&pin=1")
        admin_api_client.delete(f"/api/v1/admin/comment/{ids[1]}?site=remark&url={url}")

        # Paginated first page includes pinned list (without deleted pin)
        first = api_client.get(f"/api/v1/find?site=remark&url={url}&format=tree&sort=+time&limit=1")
        assert first.status_code == status.HTTP_200_OK
        assert [c["id"] for c in first.data["pinned"]] == [ids[0], reply_id]

        # Later page omits pinned
        second = api_client.get(
            f"/api/v1/find?site=remark&url={url}&format=tree&sort=+time&limit=1"
            f"&offset_id={first.data['info']['last_comment']}"
        )
        assert "pinned" not in second.data

        # Unpaginated or whole-thread page omits pinned
        full = api_client.get(f"/api/v1/find?site=remark&url={url}&format=tree&sort=+time")
        assert "pinned" not in full.data
        whole = api_client.get(
            f"/api/v1/find?site=remark&url={url}&format=tree&sort=+time&limit=10"
        )
        assert whole.data["info"]["count_left"] == 0
        assert "pinned" not in whole.data

    def test_last_comments_vote_is_per_user(
        self, api_client, authenticated_api_client, another_api_client, comment_site
    ):
        url = "https://radio-t.com/last-vote"
        r = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "vote target", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        cid = r.data["id"]

        v = another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1")
        assert v.status_code == status.HTTP_200_OK

        # Voter sees vote=1, anonymous & author see vote=0
        seen_voter = another_api_client.get("/api/v1/last/5?site=remark").data[0]
        seen_anon = api_client.get("/api/v1/last/5?site=remark").data[0]
        seen_author = authenticated_api_client.get("/api/v1/last/5?site=remark").data[0]

        assert seen_voter["score"] == 1 and seen_voter["vote"] == 1
        assert seen_anon["score"] == 1 and seen_anon["vote"] == 0
        assert seen_author["score"] == 1 and seen_author["vote"] == 0

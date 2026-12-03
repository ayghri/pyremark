"""Conformance tests ported from remark42/backend/app/rest/api/rest_private_test.go."""

from __future__ import annotations

import datetime

import pytest
from django.utils import timezone
from rest_framework import status

from comments.models import PyRemark42Comment, SiteUserStatus
from comments.services import errors
from pages.models import Page


@pytest.mark.django_db
class TestRestPrivateConformance:
    """Port of rest_private_test.go."""

    def test_create_filtered_code_preserves_orig_and_escapes_html(
        self, authenticated_api_client, comment_site
    ):
        url = "https://radio-t.com/code-post"
        resp = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "`foo<bar>`", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert resp.status_code == status.HTTP_201_CREATED
        assert resp.data["orig"] == "`foo<bar>`"
        assert "foo" in resp.data["text"]
        assert "bar" in resp.data["text"]
        assert "<bar>" not in resp.data["text"]

    def test_create_on_old_post_respects_read_only_age(
        self, authenticated_api_client, comment_site
    ):
        comment_site.auto_close_days = 10
        comment_site.save(update_fields=["auto_close_days"])
        url = "https://radio-t.com/aged"

        r1 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "initial", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert r1.status_code == status.HTTP_201_CREATED
        page = Page.objects.get(site=comment_site, url=url)

        # 5 days old: still writable
        page.first_comment_at = timezone.now() - datetime.timedelta(days=5)
        page.save(update_fields=["first_comment_at"])
        r2 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "still ok", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert r2.status_code == status.HTTP_201_CREATED

        # 15 days old: rejected 403 read-only
        page.first_comment_at = timezone.now() - datetime.timedelta(days=15)
        page.save(update_fields=["first_comment_at"])
        r3 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "too late", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert r3.status_code == status.HTTP_403_FORBIDDEN
        assert r3.data["code"] == errors.ERR_READ_ONLY

    @pytest.mark.parametrize(
        ("text", "expected_error"),
        [
            ("Щ" * 2049, "comment text exceeded max allowed size 2048 (2049)"),
            ("", "empty comment text"),
            ("abcd", "comment text is smaller than min allowed size 5 (4)"),
            ("a link [here](url)", "links should start with mailto:, http:// or https://"),
            (
                "a link [here](javascript:alert(1))",
                "links should start with mailto:, http:// or https://",
            ),
        ],
    )
    def test_validation_rules_on_both_create_and_update(
        self, authenticated_api_client, comment_site, text, expected_error
    ):
        comment_site.min_comment_size = 5
        comment_site.max_comment_size = 2048
        comment_site.save(update_fields=["min_comment_size", "max_comment_size"])
        url = "https://radio-t.com/val"

        created = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "original text", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert created.status_code == status.HTTP_201_CREATED
        cid = created.data["id"]

        # Create rejected
        rc = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": text, "locator": {"site": "remark", "url": url}},
            format="json",
        )
        assert rc.status_code == status.HTTP_400_BAD_REQUEST
        assert rc.data["code"] == errors.ERR_COMMENT_VALIDATION
        assert rc.data["error"] == expected_error

        # Update rejected identically and leaves stored comment untouched
        ru = authenticated_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"text": text, "summary": "edit"},
            format="json",
        )
        assert ru.status_code == status.HTTP_400_BAD_REQUEST
        assert ru.data["code"] == errors.ERR_COMMENT_VALIDATION
        assert ru.data["error"] == expected_error

        stored = PyRemark42Comment.objects.get(pk=int(cid))
        assert stored.orig == "original text"
        assert stored.last_edited_at is None

    @pytest.mark.parametrize(
        ("text", "refused"),
        [
            ("What the **du**ck is that?", True),
            ("What the du<b></b>ck is that?", True),
            ("What the du<!-- -->ck is that?", True),
            ("What the du&shy;ck is that?", True),
            ("What the du\u200bck is that?", True),
            ("What the du<br>ck is that?", True),
            ("see [this](https://example.com/d%75ck) page", True),
            ("What the du ck is that?", False),
            ("What the du\nck is that?", False),
            ("What the du\n\nck is that?", False),
            ("- du\n- ck", False),
            ("What the du&lt;b&gt;&lt;/b&gt;ck is that?", False),
            ("What the du`<b></b>`ck is that?", False),
        ],
    )
    def test_restricted_words_split_by_markup_on_create_and_edit(
        self, authenticated_api_client, comment_site, text, refused
    ):
        comment_site.restricted_words = ["duck"]
        comment_site.save(update_fields=["restricted_words"])
        url = "https://radio-t.com/rw"

        base = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "What the quack is that?", "locator": {"site": "remark", "url": url}},
            format="json",
        )
        cid = base.data["id"]

        rc = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": text, "locator": {"site": "remark", "url": url}},
            format="json",
        )
        ru = authenticated_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"text": text, "summary": "edit"},
            format="json",
        )
        if refused:
            assert rc.status_code == status.HTTP_400_BAD_REQUEST
            assert rc.data["code"] == errors.ERR_COMMENT_RESTRICT_WORDS
            assert ru.status_code == status.HTTP_400_BAD_REQUEST
            assert ru.data["code"] == errors.ERR_COMMENT_RESTRICT_WORDS
        else:
            assert rc.status_code == status.HTTP_201_CREATED
            assert ru.status_code == status.HTTP_200_OK

    def test_update_sanitizes_summary_on_write_and_read_and_hides_voters(
        self, api_client, authenticated_api_client, another_api_client, comment_site
    ):
        url = "https://radio-t.com/upd"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "initial", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        # Another user votes
        another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1")

        # Author edits with XSS summary
        upd = authenticated_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"text": "updated text", "summary": '<script>alert(1)</script><b>why</b> & "how"'},
            format="json",
        )
        assert upd.status_code == status.HTTP_200_OK
        assert "<script>" not in upd.data["edit"]["summary"]
        assert "why" in upd.data["edit"]["summary"]
        assert "votes" not in upd.data
        assert "voted_ips" not in upd.data
        assert upd.data["score"] == 1

        # Even if raw DB holds an unsanitized summary, read sanitizes it
        PyRemark42Comment.objects.filter(pk=int(cid)).update(
            edit_summary="<script>alert(1)</script><b>stored</b>"
        )
        by_id = api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data
        assert by_id["edit"]["summary"] == "stored"

    def test_update_deleted_blocked_readonly_zero_edit_time_and_non_owner(
        self,
        api_client,
        authenticated_api_client,
        another_api_client,
        admin_api_client,
        comment_site,
    ):
        url = "https://radio-t.com/edge"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "orig", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        # Non-owner edit -> 403
        not_owner = another_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"text": "hijack"},
            format="json",
        )
        assert not_owner.status_code == status.HTTP_403_FORBIDDEN
        assert not_owner.data["code"] == errors.ERR_NO_ACCESS

        # Blocked user cannot edit text, but CAN still delete own comment
        me = authenticated_api_client.get("/api/v1/user?site=remark").data
        SiteUserStatus.objects.create(
            site=comment_site,
            user_id=me["id"],
            is_blocked=True,
            blocked_until=timezone.now() + datetime.timedelta(hours=1),
        )
        blk_edit = authenticated_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"text": "edited while blocked"},
            format="json",
        )
        assert blk_edit.status_code == status.HTTP_403_FORBIDDEN
        assert blk_edit.data["code"] == errors.ERR_USER_BLOCKED

        blk_del = authenticated_api_client.put(
            f"/api/v1/comment/{cid}?site=remark&url={url}",
            {"delete": True, "text": ""},  # empty text allowed on delete
            format="json",
        )
        assert blk_del.status_code == status.HTTP_200_OK
        assert blk_del.data["delete"] is True
        assert blk_del.data["text"] == ""

        # Unblock and test editing an admin-deleted comment -> 400, repeated delete -> 200
        SiteUserStatus.objects.filter(site=comment_site, user_id=me["id"]).delete()
        cid2 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "will be deleted", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        admin_api_client.delete(f"/api/v1/admin/comment/{cid2}?site=remark&url={url}")
        edit_del = authenticated_api_client.put(
            f"/api/v1/comment/{cid2}?site=remark&url={url}",
            {"text": "back again"},
            format="json",
        )
        assert edit_del.status_code == status.HTTP_400_BAD_REQUEST
        assert edit_del.data["code"] == errors.ERR_COMMENT_REJECTED
        repeat_del = authenticated_api_client.put(
            f"/api/v1/comment/{cid2}?site=remark&url={url}",
            {"delete": True},
            format="json",
        )
        assert repeat_del.status_code == status.HTTP_200_OK
        assert repeat_del.data["delete"] is True

        # Read-only post: regular user cannot edit, admin can edit own, regular user can delete own
        cid3 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "u text", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        cid_adm = admin_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "a text", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        admin_api_client.put(f"/api/v1/admin/readonly?site=remark&url={url}&ro=1")

        ro_u = authenticated_api_client.put(
            f"/api/v1/comment/{cid3}?site=remark&url={url}", {"text": "nope"}, format="json"
        )
        assert ro_u.status_code == status.HTTP_403_FORBIDDEN
        assert ro_u.data["code"] == errors.ERR_READ_ONLY

        ro_adm = admin_api_client.put(
            f"/api/v1/comment/{cid_adm}?site=remark&url={url}", {"text": "admin ok"}, format="json"
        )
        assert ro_adm.status_code == status.HTTP_200_OK

        ro_u_del = authenticated_api_client.put(
            f"/api/v1/comment/{cid3}?site=remark&url={url}", {"delete": True}, format="json"
        )
        assert ro_u_del.status_code == status.HTTP_200_OK
        assert ro_u_del.data["delete"] is True

        # Zero edit_duration blocks regular user edit & delete, admin_edit=True allows admin edit
        admin_api_client.put(f"/api/v1/admin/readonly?site=remark&url={url}&ro=0")
        comment_site.edit_duration = 0
        comment_site.admin_edit = True
        comment_site.save(update_fields=["edit_duration", "admin_edit"])

        cid4 = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "no edits", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        for body in ({"text": "try"}, {"delete": True}):
            rz = authenticated_api_client.put(
                f"/api/v1/comment/{cid4}?site=remark&url={url}", body, format="json"
            )
            assert rz.status_code == status.HTTP_400_BAD_REQUEST
            assert rz.data["code"] == errors.ERR_COMMENT_EDIT_EXPIRED

        rz_adm = admin_api_client.put(
            f"/api/v1/comment/{cid_adm}?site=remark&url={url}",
            {"text": "admin ok 2"},
            format="json",
        )
        assert rz_adm.status_code == status.HTTP_200_OK

    def test_delete_child_then_parent_flow(
        self, authenticated_api_client, admin_api_client, comment_site
    ):
        url = "https://radio-t.com/parent-child"
        p_id = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "parent", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        c1_id = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "child 1", "pid": p_id, "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]
        c2_id = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "child 2", "pid": p_id, "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        # Parent cannot be edited or deleted while children exist
        assert (
            authenticated_api_client.put(
                f"/api/v1/comment/{p_id}?site=remark&url={url}", {"text": "edit"}, format="json"
            ).status_code
            == status.HTTP_400_BAD_REQUEST
        )
        # Delete first child
        assert (
            authenticated_api_client.put(
                f"/api/v1/comment/{c1_id}?site=remark&url={url}", {"delete": True}, format="json"
            ).status_code
            == status.HTTP_200_OK
        )
        # Still 1 child -> parent delete fails
        assert (
            authenticated_api_client.put(
                f"/api/v1/comment/{p_id}?site=remark&url={url}", {"delete": True}, format="json"
            ).status_code
            == status.HTTP_400_BAD_REQUEST
        )
        # Admin deletes second child -> parent delete now succeeds
        assert (
            admin_api_client.delete(
                f"/api/v1/admin/comment/{c2_id}?site=remark&url={url}"
            ).status_code
            == status.HTTP_200_OK
        )
        assert (
            authenticated_api_client.put(
                f"/api/v1/comment/{p_id}?site=remark&url={url}", {"delete": True}, format="json"
            ).status_code
            == status.HTTP_200_OK
        )
        counts = admin_api_client.post("/api/v1/counts?site=remark", [url], format="json").data
        assert counts == [{"url": url, "count": 0}]

    def test_vote_full_cycle_and_anon_vote_flag(
        self,
        api_client,
        authenticated_api_client,
        another_api_client,
        anon_api_client,
        admin_api_client,
        comment_site,
    ):
        url = "https://radio-t.com/votes"
        cid = authenticated_api_client.post(
            "/api/v1/comment?site=remark",
            {"text": "votable", "locator": {"site": "remark", "url": url}},
            format="json",
        ).data["id"]

        # Upvote -> double rejected -> downvote cancels to 0 -> downvote to -1 -> double rejected
        assert (
            another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1").status_code
            == 200
        )
        assert (
            another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1").status_code
            == 400
        )

        c = another_api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data
        assert c["score"] == 1 and c["vote"] == 1
        assert "votes" not in c and "voted_ips" not in c

        assert (
            another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=-1").status_code
            == 200
        )
        c = another_api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data
        assert c["score"] == 0 and c["vote"] == 0

        assert (
            another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=-1").status_code
            == 200
        )
        c = another_api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data
        assert c["score"] == -1 and c["vote"] == -1
        assert (
            another_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=-1").status_code
            == 400
        )

        # Unauthenticated & other user see score=-1, vote=0
        assert api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data["vote"] == 0
        assert admin_api_client.get(f"/api/v1/id/{cid}?site=remark&url={url}").data["vote"] == 0

        # Anon vote rejected when anon_vote=False, allowed when anon_vote=True
        comment_site.anon_vote = False
        comment_site.save(update_fields=["anon_vote"])
        assert (
            anon_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1").status_code
            == 403
        )

        comment_site.anon_vote = True
        comment_site.save(update_fields=["anon_vote"])
        assert (
            anon_api_client.put(f"/api/v1/vote/{cid}?site=remark&url={url}&vote=1").status_code
            == 200
        )

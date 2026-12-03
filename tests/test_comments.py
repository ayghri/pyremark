"""Tests for PyRemark42Comment model and core Remark42 commenting services."""

import datetime

import pytest
from django.utils import timezone

from comments.models import PyRemark42Comment
from comments.services import errors
from comments.services.formatting import (
    CommentValidationError,
    format_comment_text,
    sanitize_url,
    shorten_auto_links,
    validate_comment_text,
)
from comments.services.restricted_words import matches_restricted_words
from comments.services.tree import build_tree
from comments.services.voting import VoteError, calculate_controversy, cast_vote, voter_network


class TestPyRemark42CommentModel:
    def test_display_names(self, comment, anonymous_comment, user):
        assert comment.commenter_display_name == user.get_full_name()
        assert anonymous_comment.commenter_display_name == "Anon"

    def test_soft_delete_clears_content_and_votes(self, comment, user):
        comment.score = 5
        comment.is_pinned = True
        comment.save()
        comment.soft_delete(user=user)
        comment.refresh_from_db()

        assert comment.is_deleted is True
        assert comment.comment == ""
        assert comment.orig == ""
        assert comment.score == 0
        assert comment.is_pinned is False
        assert comment.deleted_by == user

    def test_within_edit_window(self, comment):
        assert comment.within_edit_window(300) is True
        assert comment.within_edit_window(0) is False
        comment.submit_date = timezone.now() - datetime.timedelta(minutes=10)
        comment.save(update_fields=["submit_date"])
        assert comment.within_edit_window(300) is False


class TestFormattingAndValidation:
    def test_markdown_and_sanitization(self):
        md = (
            "Hello **world** ~~strike~~\n\n<script>alert(1)</script>\n\n[link](https://example.com)"
        )
        rendered = format_comment_text(md)
        assert "<strong>world</strong>" in rendered
        assert "<del>strike</del>" in rendered
        assert "<script>" not in rendered
        assert "alert(1)" not in rendered
        assert 'rel="nofollow ugc"' in rendered

    def test_code_highlighting_and_lazy_images(self):
        md = "```python\nx = 1\n```\n\n![pic](https://example.com/a.png)"
        rendered = format_comment_text(md)
        assert "chroma" in rendered
        assert 'loading="lazy"' in rendered

    def test_latex_math_rendering_and_safety(self):
        # Inline math ($...$ and \(...\)) preserves subscripts without turning them into <em>
        inline = format_comment_text(r"Energy $E = mc^2$ and $x_1 + x_2$ and \(a^2 + b^2\)")
        assert inline.count('display="inline"') == 3
        assert "<msup>" in inline
        assert "<msub>" in inline
        assert "<em>" not in inline

        # Block math ($$...$$, \[...\], and ```math```)
        block = format_comment_text(
            "$$\n\\int_0^\\infty e^{-x^2}\\,dx = \\frac{\\sqrt{\\pi}}{2}\n$$\n\n"
            "\\[\\sum_{i=1}^n i\\]\n\n"
            "```math\n\\alpha + \\beta\n```"
        )
        assert block.count('display="block"') == 3
        assert "<mfrac>" in block
        assert "<msqrt>" in block

        # Code spans and plain currency are NOT rendered as math
        plain = format_comment_text("Code `$E=mc^2$` and price $5 and $10.")
        assert "<math" not in plain
        assert "<code>$E=mc^2$</code>" in plain

        # XSS inside math delimiters is never executable HTML
        xss = format_comment_text("$<script>alert(1)</script>$")
        assert "<script>" not in xss

    def test_shorten_auto_links(self):
        long_url = "https://example.com/very/long/path/that/definitely/exceeds/forty/eight/chars"
        html = f'<a href="{long_url}">{long_url}</a>'
        shortened = shorten_auto_links(html, maximum=48)
        assert "..." in shortened
        assert f'href="{long_url}"' in shortened

    def test_validate_comment_rules(self):
        validate_comment_text("Valid [link](https://example.com) and [mail](mailto:a@b.com)")

        with pytest.raises(CommentValidationError, match="empty"):
            validate_comment_text("   ")

        with pytest.raises(CommentValidationError, match="max allowed size"):
            validate_comment_text("a" * 11, max_size=10)

        with pytest.raises(CommentValidationError, match="min allowed size"):
            validate_comment_text("hi", min_size=5)

        with pytest.raises(CommentValidationError, match="mailto:, http:// or https://"):
            validate_comment_text("Click [here](/relative/path)")

        with pytest.raises(CommentValidationError, match="mailto:, http:// or https://"):
            validate_comment_text("Click [xss](javascript:alert(1))")

        # Relative-looking text inside code blocks is fine
        validate_comment_text("`[not a link](/relative)`")

    def test_sanitize_url(self):
        assert sanitize_url("https://example.com/post") == "https://example.com/post"
        assert sanitize_url("javascript:alert(1)") == ""
        assert sanitize_url("//evil.com/path") == ""


class TestRestrictedWords:
    def test_exact_and_wildcard_matching(self):
        patterns = ["badword", "spam*", "*coin"]
        assert matches_restricted_words(patterns, "<p>This has badword inside</p>") is True
        assert matches_restricted_words(patterns, "<p>spammer alert</p>") is True
        assert matches_restricted_words(patterns, "<p>buy altcoin now</p>") is True
        assert matches_restricted_words(patterns, "<p>completely clean text</p>") is False

    def test_obfuscation_resistance(self):
        # HTML tag split inside word
        assert matches_restricted_words(["badword"], "<p>bad<b>word</b></p>") is True
        # Zero-width space inside word
        assert matches_restricted_words(["badword"], "<p>bad\u200bword</p>") is True
        # Percent-encoded URL
        assert (
            matches_restricted_words(["badword"], '<a href="https://ex.com/%62adword">link</a>')
            is True
        )


@pytest.mark.django_db
class TestVotingService:
    def test_upvote_downvote_and_toggle_cancel(self, comment):
        updated = cast_vote(comment, "voter_1", vote_up=True, voter_ip="1.2.3.4")
        assert updated.score == 1
        assert updated.like_count == 1
        assert updated.dislike_count == 0

        # Double same-direction vote rejected
        with pytest.raises(VoteError) as exc:
            cast_vote(comment, "voter_1", vote_up=True, voter_ip="1.2.3.4")
        assert exc.value.code == errors.ERR_VOTE_DBL

        # Opposite vote cancels back to 0 (Remark42 "+ - -" semantics)
        updated = cast_vote(comment, "voter_1", vote_up=False, voter_ip="1.2.3.4")
        assert updated.score == 0
        assert updated.like_count == 0
        assert updated.dislike_count == 0

        # Next downvote applies -1
        updated = cast_vote(comment, "voter_1", vote_up=False, voter_ip="1.2.3.4")
        assert updated.score == -1
        assert updated.dislike_count == 1

    def test_self_vote_rejected(self, comment):
        with pytest.raises(VoteError) as exc:
            cast_vote(comment, comment.effective_author_id, vote_up=True)
        assert exc.value.code == errors.ERR_VOTE_SELF

    def test_positive_score_and_max_votes(self, comment, comment_site):
        comment_site.positive_score = True
        comment_site.max_votes = 1
        comment_site.save()

        with pytest.raises(VoteError) as exc:
            cast_vote(comment, "voter_a", vote_up=False)
        assert exc.value.code == errors.ERR_VOTE_MIN_SCORE

        cast_vote(comment, "voter_a", vote_up=True)
        with pytest.raises(VoteError) as exc:
            cast_vote(comment, "voter_b", vote_up=True)
        assert exc.value.code == errors.ERR_VOTE_MAX

    def test_same_ip_vote_restriction_and_ipv6_mask(self, comment, comment_site):
        assert voter_network("192.168.1.5") == "192.168.1.5"
        assert voter_network("2001:db8:abcd:0012::1") == "2001:db8:abcd:12::/64"
        assert voter_network("2001:db8:abcd:0012::99") == "2001:db8:abcd:12::/64"

        comment_site.restrict_same_ip_votes = True
        comment_site.save()

        cast_vote(comment, "voter_1", vote_up=True, voter_ip="2001:db8:abcd:12::1")
        with pytest.raises(VoteError) as exc:
            cast_vote(comment, "voter_2", vote_up=True, voter_ip="2001:db8:abcd:12::99")
        assert exc.value.code == errors.ERR_ACTION_REJECTED

    def test_controversy_formula(self):
        assert calculate_controversy(5, 0) == 0.0
        assert calculate_controversy(0, 5) == 0.0
        assert calculate_controversy(5, 5) == pytest.approx(10.0)
        assert calculate_controversy(4, 2) == pytest.approx(6.0**0.5)


class TestTreeService:
    def _env(self, cid, pid="", ts_offset=0, score=0, controversy=0.0, deleted=False, pin=False):
        ts = datetime.datetime(
            2026, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc
        ) + datetime.timedelta(minutes=ts_offset)
        return {
            "data": {"id": cid, "pid": pid, "delete": deleted},
            "_id": cid,
            "_pid": pid,
            "_ts": ts,
            "_score": score,
            "_controversy": controversy,
            "_deleted": deleted,
            "_pin": pin,
        }

    def test_multilevel_nesting_and_deleted_pruning(self):
        items = [
            self._env(
                "1", "", ts_offset=0, deleted=True
            ),  # deleted with visible reply -> keep tombstone
            self._env("2", "1", ts_offset=1),
            self._env("3", "2", ts_offset=2),  # level 2 reply
            self._env("4", "", ts_offset=3, deleted=True),  # deleted with no replies -> prune
            self._env(
                "5", "", ts_offset=4, deleted=True
            ),  # deleted with only deleted reply -> prune
            self._env("6", "5", ts_offset=5, deleted=True),
        ]
        nodes, count_left, last_id, pinned = build_tree(items, sort_type="+time")
        assert len(nodes) == 1
        assert nodes[0]["comment"]["id"] == "1"
        assert nodes[0]["replies"][0]["comment"]["id"] == "2"
        assert nodes[0]["replies"][0]["replies"][0]["comment"]["id"] == "3"

    def test_active_score_and_controversy_sorting(self):
        items = [
            self._env("1", "", ts_offset=0, score=1, controversy=1.0),
            self._env("2", "", ts_offset=5, score=10, controversy=2.0),
            self._env("3", "1", ts_offset=20),  # makes thread 1 most recently active
        ]
        by_active, *_ = build_tree(items, sort_type="-active")
        assert [n["comment"]["id"] for n in by_active] == ["1", "2"]

        by_score, *_ = build_tree(items, sort_type="-score")
        assert [n["comment"]["id"] for n in by_score] == ["2", "1"]

        by_controversy, *_ = build_tree(items, sort_type="-controversy")
        assert [n["comment"]["id"] for n in by_controversy] == ["2", "1"]

    def test_pagination_and_pinned(self):
        items = [
            self._env("1", "", ts_offset=0),
            self._env("2", "", ts_offset=1),
            self._env("3", "", ts_offset=2, pin=True),
        ]
        nodes, count_left, last_id, pinned = build_tree(items, sort_type="+time", limit=1)
        assert len(nodes) == 1
        assert nodes[0]["comment"]["id"] == "1"
        assert count_left == 2
        assert last_id == "1"
        assert len(pinned) == 1 and pinned[0]["id"] == "3"

        # Next page using offset_id
        nodes2, count_left2, last_id2, pinned2 = build_tree(
            items, sort_type="+time", limit=2, offset_id="1"
        )
        assert [n["comment"]["id"] for n in nodes2] == ["2", "3"]
        assert count_left2 == 0
        assert pinned2 == []


@pytest.mark.django_db
class TestRobustCommentCounting:
    """Ensure unapproved ancestors, orphans, and cycles never inflate comment counts or leak."""

    def _make_comment(
        self,
        page,
        text: str,
        *,
        parent=None,
        is_public: bool = True,
        is_deleted: bool = False,
        is_removed: bool = False,
        author_id: str = "u_1",
        user_name: str = "Alice",
        ts_offset_sec: int = 0,
    ):
        from django.contrib.contenttypes.models import ContentType
        from django.contrib.sites.models import Site
        from django.utils import timezone

        ct = ContentType.objects.get_for_model(page.__class__)
        django_site = Site.objects.get_current()
        c = PyRemark42Comment.objects.create(
            content_type=ct,
            object_pk=str(page.pk),
            site=django_site,
            page=page,
            parent_id=parent.id if parent else 0,
            user_name=user_name,
            author_id=author_id,
            comment=f"<p>{text}</p>",
            orig=text,
            is_public=is_public,
            is_deleted=is_deleted,
            is_removed=is_removed,
            submit_date=timezone.now() + datetime.timedelta(seconds=ts_offset_sec),
        )
        return c

    def test_unapproved_parent_excludes_approved_descendants_everywhere(
        self, api_client, comment_site, page
    ):
        # Unapproved root with approved reply + approved grandchild
        root = self._make_comment(page, "pending root", is_public=False, author_id="u_root")
        child = self._make_comment(
            page,
            "approved child",
            parent=root,
            is_public=True,
            author_id="u_child",
            ts_offset_sec=5,
        )
        self._make_comment(
            page,
            "approved grandchild",
            parent=child,
            is_public=True,
            author_id="u_grand",
            ts_offset_sec=10,
        )
        page.update_comment_count()

        assert page.comment_count == 0
        assert page.first_comment_at is None
        assert page.last_comment_at is None

        # /api/v1/find (tree and plain) for public viewer
        for fmt in ("tree", "plain"):
            r_find = api_client.get(f"/api/v1/find?site=remark&url={page.url}&format={fmt}")
            assert r_find.status_code == 200
            assert r_find.data["comments"] == []
            assert r_find.data["info"]["count"] == 0

        # /api/v1/count, /api/v1/counts, /api/v1/info, /api/v1/list
        assert api_client.get(f"/api/v1/count?site=remark&url={page.url}").data["count"] == 0
        counts = api_client.post("/api/v1/counts?site=remark", [page.url], format="json").data
        assert counts == [{"url": page.url, "count": 0}]
        assert api_client.get(f"/api/v1/info?site=remark&url={page.url}").data["count"] == 0
        listed = api_client.get("/api/v1/list?site=remark").data
        assert any(p["url"] == page.url and p["count"] == 0 for p in listed)

        # Site-wide feeds must NOT leak approved replies under unapproved parent
        assert api_client.get("/api/v1/last/10?site=remark").data == []
        u_resp = api_client.get("/api/v1/comments?site=remark&user=u_child").data
        assert u_resp == {"comments": [], "count": 0}
        rss = api_client.get(f"/api/v1/rss/post?site=remark&url={page.url}").content.decode()
        assert "<item>" not in rss

        # Now approve the root -> all 3 become reachable & counted
        root.is_public = True
        root.save(update_fields=["is_public"])
        page.update_comment_count()
        assert page.comment_count == 3
        assert api_client.get(f"/api/v1/count?site=remark&url={page.url}").data["count"] == 3
        r_after = api_client.get(f"/api/v1/find?site=remark&url={page.url}&format=tree")
        assert r_after.data["info"]["count"] == 3
        assert len(r_after.data["comments"]) == 1

        # Unapprove middle child -> only root (1) remains counted
        child.is_public = False
        child.save(update_fields=["is_public"])
        page.update_comment_count()
        assert page.comment_count == 1
        assert api_client.get(f"/api/v1/count?site=remark&url={page.url}").data["count"] == 1

    def test_deleted_tombstone_vs_unapproved_deleted_and_orphans_cycles(self, comment_site, page):
        # 1. Approved soft-deleted root with approved reply -> reply IS counted (1)
        pub_del = self._make_comment(page, "was public", is_public=True, is_deleted=True)
        self._make_comment(page, "reply to deleted", parent=pub_del, is_public=True)

        # 2. Unapproved soft-deleted root with approved reply -> NOT counted (0)
        unpub_del = self._make_comment(page, "never approved", is_public=False, is_deleted=True)
        self._make_comment(page, "hidden reply", parent=unpub_del, is_public=True)

        # 3. Orphan with missing parent_id -> NOT counted
        orphan = self._make_comment(page, "orphan", is_public=True)
        PyRemark42Comment.objects.filter(pk=orphan.pk).update(parent_id=999999)

        # 4. Corrupted cycle A <-> B -> NOT counted, never hangs
        cyc_a = self._make_comment(page, "cyc a", is_public=True)
        cyc_b = self._make_comment(page, "cyc b", parent=cyc_a, is_public=True)
        PyRemark42Comment.objects.filter(pk=cyc_a.pk).update(parent_id=cyc_b.pk)

        page.update_comment_count()
        assert page.comment_count == 1

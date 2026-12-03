"""Tests for Remark42-compatible comment serialization."""

import pytest

from authentication.tokens import Remark42User
from comments.api.serializers import serialize_comment
from comments.models import SiteUserStatus


@pytest.mark.django_db
class TestRemark42Serialization:
    def test_serialize_comment_shape(self, comment, comment_site, page):
        data = serialize_comment(comment)
        assert data["id"] == str(comment.id)
        assert data["pid"] == ""
        assert data["text"] == comment.comment
        assert data["orig"] == comment.orig
        assert data["locator"] == {"site": comment_site.effective_site_id, "url": page.url}
        assert data["score"] == 0
        assert data["vote"] == 0
        assert data["user"]["id"] == comment.effective_author_id
        assert "ip" not in data["user"]
        assert "delete" not in data

    def test_ip_visible_only_to_admin(self, comment, comment_site):
        comment.ip_hash = "abc123hashedip"
        comment.save(update_fields=["ip_hash"])

        regular = Remark42User(id="user_other", name="Other", admin=False, site_id="remark")
        admin = Remark42User(id="admin_1", name="Admin", admin=True, site_id="remark")

        assert "ip" not in serialize_comment(comment, viewer=regular)["user"]
        assert serialize_comment(comment, viewer=admin)["user"]["ip"] == "abc123hashedip"

    def test_verified_and_blocked_flags_included(self, comment, comment_site):
        st = SiteUserStatus.objects.create(
            site=comment_site,
            user_id=comment.effective_author_id,
            is_verified=True,
            is_blocked=True,
        )
        data = serialize_comment(comment, user_statuses={st.user_id: st})
        assert data["user"]["verified"] is True
        assert data["user"]["block"] is True

    def test_deleted_comment_shape(self, comment):
        comment.soft_delete()
        data = serialize_comment(comment)
        assert data["delete"] is True
        assert data["text"] == ""
        assert "orig" not in data
        assert data["score"] == 0

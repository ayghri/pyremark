"""Tests for sites_app models and Remark42 site configuration."""

import pytest
from django.db import IntegrityError

from sites_app.models import CommentSite


class TestCommentSiteModel:
    def test_create_comment_site(self, db):
        site = CommentSite.objects.create(name="My Blog", domain="myblog.com", site_id="myblog")
        assert site.name == "My Blog"
        assert site.site_id == "myblog"
        assert site.effective_site_id == "myblog"
        assert site.is_active is True
        assert site.anonymous_comments_enabled is True
        assert site.edit_duration == 300
        assert site.low_score == -5
        assert site.critical_score == -10

    def test_site_id_defaults_to_api_key(self, db):
        site = CommentSite.objects.create(name="Auto Site", domain="auto.com")
        assert site.api_key
        assert site.site_id == site.api_key

    def test_resolve_by_site_id_or_api_key(self, comment_site):
        assert CommentSite.resolve("remark") == comment_site
        assert CommentSite.resolve(comment_site.api_key) == comment_site
        assert CommentSite.resolve("unknown") is None

        comment_site.is_active = False
        comment_site.save()
        assert CommentSite.resolve("remark") is None

    def test_domain_unique(self, db):
        CommentSite.objects.create(name="Site 1", domain="same.com")
        with pytest.raises(IntegrityError):
            CommentSite.objects.create(name="Site 2", domain="same.com")

    def test_domain_auto_added_to_allowed_domains(self, db):
        site = CommentSite.objects.create(
            name="Test Site", domain="test.com", allowed_domains=["other.com"]
        )
        assert "test.com" in site.allowed_domains
        assert "other.com" in site.allowed_domains

    def test_str_representation(self, db, comment_site):
        assert str(comment_site) == "Test Site"
        site = CommentSite.objects.create(name="", domain="noname.com")
        assert str(site) == "noname.com"


class TestDomainValidation:
    def test_exact_and_wildcard_domain_match(self, comment_site):
        assert comment_site.is_domain_allowed("https://example.com") is True
        assert comment_site.is_domain_allowed("https://sub.example.com:8443") is True
        assert comment_site.is_domain_allowed("http://localhost:3000") is True
        assert comment_site.is_domain_allowed("https://other.com") is False
        assert comment_site.is_domain_allowed("") is False


class TestRemark42Config:
    def test_get_remark42_config_shape(self, comment_site):
        cfg = comment_site.get_remark42_config(admin_ids=["admin_1"])
        assert cfg["edit_duration"] == 300
        assert cfg["max_comment_size"] == 4096
        assert cfg["low_score"] == -5
        assert cfg["critical_score"] == -10
        assert cfg["admins"] == ["admin_1"]
        assert "google" in cfg["auth_providers"]
        assert "github" in cfg["auth_providers"]
        assert "email" in cfg["auth_providers"]
        assert "anonymous" in cfg["auth_providers"]

    def test_auth_providers_omits_anonymous_when_disabled(self, comment_site_no_anonymous):
        providers = comment_site_no_anonymous.get_auth_providers()
        assert "anonymous" not in providers
        assert "email" in providers

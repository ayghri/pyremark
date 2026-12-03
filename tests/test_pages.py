"""Tests for pages models and Remark42 PostInfo behavior."""

import hashlib

import pytest
from django.db import IntegrityError
from django.utils import timezone

from pages.models import Page
from sites_app.models import CommentSite


class TestPageModel:
    def test_create_page(self, db, comment_site):
        page = Page.objects.create(
            site=comment_site,
            url="https://example.com/article",
            title="Test Article",
        )
        assert page.url == "https://example.com/article"
        assert page.comments_enabled is True
        assert page.read_only is False
        assert page.is_open is True
        assert page.url_hash == hashlib.sha256(page.url.encode()).hexdigest()

    def test_url_hash_unique_per_site(self, db, comment_site):
        Page.objects.create(site=comment_site, url="https://example.com/dup")
        with pytest.raises(IntegrityError):
            Page.objects.create(site=comment_site, url="https://example.com/dup")

    def test_same_url_different_sites(self, db, comment_site):
        site2 = CommentSite.objects.create(name="Site 2", domain="site2.com", site_id="site2")
        p1 = Page.objects.create(site=comment_site, url="https://example.com/shared")
        p2 = Page.objects.create(site=site2, url="https://example.com/shared")
        assert p1.url_hash == p2.url_hash


class TestPageReadOnly:
    def test_read_only_flag(self, db, comment_site):
        page = Page.objects.create(site=comment_site, url="https://example.com/ro", read_only=True)
        assert page.is_read_only is True
        assert page.is_open is False

    def test_read_only_by_age(self, db):
        site = CommentSite.objects.create(
            name="Auto Close", domain="autoclose.com", site_id="autoclose", auto_close_days=7
        )
        old_page = Page.objects.create(
            site=site,
            url="https://autoclose.com/old",
            first_comment_at=timezone.now() - timezone.timedelta(days=10),
        )
        fresh_page = Page.objects.create(
            site=site,
            url="https://autoclose.com/fresh",
            first_comment_at=timezone.now() - timezone.timedelta(days=2),
        )
        assert old_page.is_read_only_by_age is True
        assert old_page.is_open is False
        assert fresh_page.is_read_only_by_age is False
        assert fresh_page.is_open is True

    def test_to_post_info(self, page, comment):
        info = page.to_post_info()
        assert info["url"] == page.url
        assert info["count"] == 1
        assert "first_time" in info
        assert "last_time" in info
        assert "read_only" not in info

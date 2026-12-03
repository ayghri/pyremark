import hashlib

from django.db import models
from django.utils import timezone


class Page(models.Model):
    """Represents a post/page where comments are embedded."""

    site = models.ForeignKey(
        "sites_app.CommentSite",
        on_delete=models.CASCADE,
        related_name="pages",
    )

    # Page identification
    url = models.URLField(max_length=2000)
    url_hash = models.CharField(max_length=64, db_index=True, editable=False)

    # Page metadata (auto-fetched or manually set)
    title = models.CharField(max_length=500, blank=True)

    # Settings (override site defaults)
    comments_enabled = models.BooleanField(default=True)
    anonymous_comments_enabled = models.BooleanField(
        null=True,
        blank=True,
        help_text="Leave blank to use site default",
    )

    # Read-only / Auto-close
    read_only = models.BooleanField(
        default=False,
        help_text="Explicitly mark this post as read-only (Remark42 read_only flag)",
    )
    auto_closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)

    # Statistics (denormalized for performance)
    comment_count = models.PositiveIntegerField(default=0)

    # Timestamps
    first_comment_at = models.DateTimeField(null=True, blank=True)
    last_comment_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["site", "url_hash"], name="unique_page_per_site"),
        ]
        verbose_name = "Page"
        verbose_name_plural = "Pages"
        ordering = ["-last_comment_at", "-created_at"]

    def __str__(self):
        return self.title or self.url[:80]

    def save(self, *args, **kwargs):
        if not self.url_hash:
            self.url_hash = hashlib.sha256(self.url.encode()).hexdigest()
        super().save(*args, **kwargs)

    @property
    def allows_anonymous(self) -> bool:
        """Check if anonymous comments are allowed."""
        if self.anonymous_comments_enabled is not None:
            return self.anonymous_comments_enabled
        return self.site.anonymous_comments_enabled

    @property
    def is_read_only_by_age(self) -> bool:
        """Check whether the post is read-only due to site readonly_age (auto_close_days)."""
        if self.site.auto_close_days > 0 and self.first_comment_at:
            close_date = self.first_comment_at + timezone.timedelta(days=self.site.auto_close_days)
            return timezone.now() > close_date
        return False

    @property
    def is_read_only(self) -> bool:
        """Check if the post is read-only for any reason (Remark42 semantics)."""
        return (
            self.read_only
            or not self.comments_enabled
            or self.auto_closed
            or self.is_read_only_by_age
        )

    @property
    def is_open(self) -> bool:
        """Check if comments are open for this page."""
        return not self.is_read_only

    def compute_comment_stats(self):
        """Compute accurate (count, first_at, last_at) for publicly reachable active comments.

        Only approved, non-deleted, non-removed comments whose entire ancestor chain up to a
        root comment on this page is public (`is_public=True`) are counted. Approved replies
        under an unapproved parent (or orphaned/cyclic parents) are excluded.
        """
        from comments.models import PyRemark42Comment
        from comments.services.tree import compute_reachable_active_ids

        rows = list(
            PyRemark42Comment.objects.filter(page=self).values_list(
                "id", "parent_id", "is_public", "is_deleted", "is_removed", "submit_date"
            )
        )
        _, active_ids = compute_reachable_active_ids(
            (cid, pid, bool(is_public), bool(is_public and not is_deleted and not is_removed))
            for cid, pid, is_public, is_deleted, is_removed, _ in rows
        )
        if not active_ids:
            return 0, None, None
        timestamps = [ts for cid, _, _, _, _, ts in rows if cid in active_ids and ts is not None]
        first_at = min(timestamps) if timestamps else None
        last_at = max(timestamps) if timestamps else None
        return len(active_ids), first_at, last_at

    def update_comment_count(self):
        """Update denormalized comment count and first/last timestamps."""
        count, first_at, last_at = self.compute_comment_stats()
        self.comment_count = count
        self.first_comment_at = first_at
        self.last_comment_at = last_at
        self.save(update_fields=["comment_count", "first_comment_at", "last_comment_at"])

    def to_post_info(self) -> dict:
        """Return Remark42 PostInfo dict."""
        info = {
            "url": self.url,
            "count": self.comment_count,
            "count_left": 0,
        }
        if self.is_read_only:
            info["read_only"] = True
        if self.first_comment_at:
            info["first_time"] = self.first_comment_at.isoformat().replace("+00:00", "Z")
        if self.last_comment_at:
            info["last_time"] = self.last_comment_at.isoformat().replace("+00:00", "Z")
        return info

    @classmethod
    def get_for_url(cls, site, url: str) -> "Page | None":
        """Lookup an existing page by site and URL."""
        url_hash = hashlib.sha256(url.encode()).hexdigest()
        return cls.objects.filter(site=site, url_hash=url_hash).first()

    @classmethod
    def get_or_create_for_url(cls, site, url: str, title: str = "") -> "Page":
        """Get or create a page for the given URL."""
        url_hash = hashlib.sha256(url.encode()).hexdigest()

        page, created = cls.objects.get_or_create(
            site=site,
            url_hash=url_hash,
            defaults={"url": url, "title": title, "comments_enabled": True},
        )

        # Update title if provided and page exists without one
        if not created and title and not page.title:
            page.title = title
            page.save(update_fields=["title"])

        return page

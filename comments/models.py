from django.db import models
from django.utils import timezone
from django_comments_xtd.models import XtdComment


class PyRemark42Comment(XtdComment):
    """Extended XtdComment storing Remark42-compatible comment data."""

    # Link to our Page model
    page = models.ForeignKey(
        "pages.Page",
        on_delete=models.CASCADE,
        related_name="page_comments",
        null=True,
        blank=True,
    )

    # External/imported ID (UUID or Disqus/WordPress/Commento ID preserved on import)
    external_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        help_text="Original external/imported comment ID",
    )
    imported = models.BooleanField(default=False)

    # Original raw Markdown text (self.comment stores sanitized rendered HTML)
    orig = models.TextField(blank=True, help_text="Original Markdown source")

    # Post title captured at comment creation time
    post_title = models.CharField(max_length=500, blank=True)

    # Remark42 user identity metadata
    author_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        help_text="Remark42 user ID (e.g. 'anonymous_...', 'email_...', 'google_...')",
    )
    author_picture = models.URLField(max_length=500, blank=True)
    ip_hash = models.CharField(max_length=64, blank=True)

    # Anonymous commenter tracking (session-based)
    anonymous_session_key = models.CharField(
        max_length=64,
        blank=True,
        db_index=True,
        help_text="Session key for anonymous users",
    )

    # Anonymous display name
    anonymous_name = models.CharField(max_length=100, blank=True)

    # Social link (visible to admins only)
    social_link = models.URLField(max_length=200, blank=True)

    # Spam/moderation metadata
    spam_score = models.FloatField(default=0.0)
    moderation_reason = models.CharField(max_length=200, blank=True)

    # User agent (for moderation)
    user_agent = models.CharField(max_length=500, blank=True)

    # Edit history
    edit_count = models.PositiveIntegerField(default=0)
    last_edited_at = models.DateTimeField(null=True, blank=True)
    edit_summary = models.CharField(max_length=500, blank=True)

    # Pinning
    is_pinned = models.BooleanField(default=False)

    # Vote counts & scores (denormalized for performance)
    like_count = models.PositiveIntegerField(default=0)
    dislike_count = models.PositiveIntegerField(default=0)
    score = models.IntegerField(default=0)
    controversy = models.FloatField(default=0.0)

    # Flag count
    flag_count = models.PositiveIntegerField(default=0)

    # Soft delete - hidden from public but preserved for reply tree integrity & admins
    is_deleted = models.BooleanField(default=False)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="deleted_comments",
    )

    class Meta:
        verbose_name = "Comment"
        verbose_name_plural = "Comments"
        ordering = ["submit_date"]

    @property
    def commenter_display_name(self) -> str:
        """Get display name for commenter."""
        if self.user and self.user.is_authenticated:
            return self.user.get_full_name() or self.user.username
        return self.anonymous_name or self.user_name or "Anonymous"

    @property
    def effective_author_id(self) -> str:
        """Get canonical Remark42 user ID for this comment's author."""
        if self.author_id:
            return self.author_id
        if self.user_id:
            return f"user_{self.user_id}"
        if self.anonymous_session_key:
            return f"anonymous_{self.anonymous_session_key}"
        return "anonymous"

    @property
    def is_pending(self) -> bool:
        """Check if comment is pending moderation."""
        return not self.is_public and not self.is_removed and not self.is_deleted

    def within_edit_window(self, edit_duration_seconds: int) -> bool:
        """Return True if the comment is still within the configured edit duration."""
        if edit_duration_seconds <= 0:
            return False
        if not self.submit_date:
            return False
        deadline = self.submit_date + timezone.timedelta(seconds=edit_duration_seconds)
        return timezone.now() <= deadline

    @property
    def remark_parent_id(self) -> str:
        """Remark42 parent ID ('' for top-level comments; XtdComment sets parent_id=id)."""
        if not self.parent_id or self.parent_id == self.id:
            return ""
        return str(self.parent_id)

    def has_active_replies(self) -> bool:
        """Return True if this comment has any non-deleted replies on the same page."""
        return (
            PyRemark42Comment.objects.filter(
                page=self.page,
                parent_id=self.id,
                is_deleted=False,
                is_removed=False,
            )
            .exclude(id=self.id)
            .exists()
        )

    def soft_delete(self, user=None):
        """Soft delete the comment (Remark42 SoftDelete: clear content, keep tombstone)."""
        self.comment = ""
        self.orig = ""
        self.post_title = ""
        self.score = 0
        self.like_count = 0
        self.dislike_count = 0
        self.controversy = 0.0
        self.is_pinned = False
        self.edit_count = 0
        self.last_edited_at = None
        self.edit_summary = ""
        self.is_deleted = True
        self.deleted_at = timezone.now()
        self.deleted_by = user
        self.save(
            update_fields=[
                "comment",
                "orig",
                "post_title",
                "score",
                "like_count",
                "dislike_count",
                "controversy",
                "is_pinned",
                "edit_count",
                "last_edited_at",
                "edit_summary",
                "is_deleted",
                "deleted_at",
                "deleted_by",
            ]
        )
        self.comment_votes.all().delete()

    def hard_delete(self):
        """Hard delete the comment (Remark42 HardDelete: clear text AND user identity)."""
        self.author_id = "deleted"
        self.user = None
        self.user_name = "deleted"
        self.user_email = ""
        self.anonymous_name = "deleted"
        self.anonymous_session_key = ""
        self.author_picture = ""
        self.ip_address = None
        self.ip_hash = ""
        self.soft_delete(user=None)
        self.save(
            update_fields=[
                "author_id",
                "user",
                "user_name",
                "user_email",
                "anonymous_name",
                "anonymous_session_key",
                "author_picture",
                "ip_address",
                "ip_hash",
            ]
        )


class UploadedImage(models.Model):
    """Image uploaded by a commenter via POST /api/v1/picture."""

    site = models.ForeignKey(
        "sites_app.CommentSite",
        on_delete=models.CASCADE,
        related_name="uploaded_images",
        null=True,
        blank=True,
    )
    user_id = models.CharField(max_length=128, db_index=True)
    user_hash = models.CharField(max_length=64, db_index=True)
    image_id = models.CharField(max_length=64, db_index=True)
    content_type = models.CharField(max_length=64)
    file = models.FileField(upload_to="pyremark42_pictures/%Y/%m/")
    size = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user_hash", "image_id"],
                name="unique_uploaded_image_path",
            ),
        ]
        ordering = ["-created_at"]

    @property
    def picture_key(self) -> str:
        return f"{self.user_hash}/{self.image_id}"

    def __str__(self):
        return self.picture_key


class CommentVote(models.Model):
    """Per-user/IP vote record matching Remark42 voting semantics."""

    VOTE_CHOICES = [
        (1, "Upvote"),
        (-1, "Downvote"),
    ]

    comment = models.ForeignKey(
        PyRemark42Comment,
        on_delete=models.CASCADE,
        related_name="comment_votes",
    )
    voter_id = models.CharField(max_length=128, db_index=True)
    ip_hash = models.CharField(max_length=64, blank=True, db_index=True)
    vote = models.SmallIntegerField(choices=VOTE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["comment", "voter_id"],
                name="unique_comment_voter",
            ),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.voter_id} -> {self.comment_id} ({self.vote:+d})"


class SiteUserStatus(models.Model):
    """Per-site user metadata matching Remark42 flags (verified, blocked, email sub)."""

    site = models.ForeignKey(
        "sites_app.CommentSite",
        on_delete=models.CASCADE,
        related_name="user_statuses",
    )
    user_id = models.CharField(max_length=128, db_index=True)
    user_name = models.CharField(max_length=200, blank=True)
    is_verified = models.BooleanField(default=False)
    is_blocked = models.BooleanField(default=False)
    blocked_until = models.DateTimeField(null=True, blank=True)
    email_subscription = models.EmailField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["site", "user_id"],
                name="unique_site_user_status",
            ),
        ]
        verbose_name = "Site User Status"
        verbose_name_plural = "Site User Statuses"

    def __str__(self):
        return f"{self.site.effective_site_id}:{self.user_id}"

    @property
    def is_currently_blocked(self) -> bool:
        """Check whether user is currently blocked (permanent or unexpired TTL)."""
        if not self.is_blocked:
            return False
        if self.blocked_until is None:
            return True
        return timezone.now() < self.blocked_until

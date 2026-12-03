from __future__ import annotations

import fnmatch
import secrets
from urllib.parse import urlparse

from django.conf import settings
from django.db import models
from django.db.models import Q


class CommentSite(models.Model):
    """Represents a website served by PyRemark42."""

    name = models.CharField(max_length=200, help_text="Display name for this site")
    domain = models.CharField(
        max_length=253,
        unique=True,
        help_text="Primary domain (e.g., example.com)",
    )

    # Remark42 site identifier (e.g., 'remark'); defaults to api_key if blank
    site_id = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        db_index=True,
        help_text="Remark42 site ID (e.g., 'remark'). Defaults to api_key when blank.",
    )

    # API key (retained for backward compatibility / default site_id)
    api_key = models.CharField(max_length=64, unique=True, db_index=True, editable=False)

    # Allowed domains (CORS + validation)
    allowed_domains = models.JSONField(
        default=list,
        blank=True,
        help_text="List of allowed domains, supports wildcards like *.example.com",
    )

    # Feature toggles
    is_active = models.BooleanField(default=True)
    anonymous_comments_enabled = models.BooleanField(default=True)
    require_email_verification = models.BooleanField(default=True)
    moderation_enabled = models.BooleanField(default=False)
    auto_approve_authenticated = models.BooleanField(default=True)

    # Social auth providers enabled for this site
    enabled_oauth_providers = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "List of auth providers, e.g. "
            "['google', 'github', 'discord', 'twitter', 'email', 'anonymous']"
        ),
    )

    # Threading settings
    max_thread_level = models.PositiveIntegerField(
        default=500,
        help_text="Maximum reply nesting depth (Remark42 default is 500)",
    )

    # Moderation / auto-close settings
    auto_close_days = models.PositiveIntegerField(
        default=0,
        help_text="Auto-close comments after N days (readonly_age; 0 = never)",
    )

    # Remark42 core commenting settings
    edit_duration = models.PositiveIntegerField(
        default=300,
        help_text="Window in seconds during which authors can edit/delete comments (0 disables)",
    )
    admin_edit = models.BooleanField(
        default=False,
        help_text="Allow admins to edit their own comments after edit_duration expires",
    )
    min_comment_size = models.PositiveIntegerField(
        default=0,
        help_text="Minimum comment length in characters (0 = no minimum)",
    )
    max_comment_size = models.PositiveIntegerField(
        default=4096,
        help_text="Maximum comment length in characters",
    )
    low_score = models.IntegerField(
        default=-5,
        help_text="Score threshold below which comments are collapsed",
    )
    critical_score = models.IntegerField(
        default=-10,
        help_text="Score threshold below which comments are hidden",
    )
    positive_score = models.BooleanField(
        default=False,
        help_text="When enabled, comment score cannot drop below 0",
    )
    max_votes = models.IntegerField(
        default=-1,
        help_text="Maximum number of votes per comment (-1 = unlimited)",
    )
    anon_vote = models.BooleanField(
        default=False,
        help_text="Allow anonymous users to vote on comments",
    )
    restrict_same_ip_votes = models.BooleanField(
        default=False,
        help_text="Prevent multiple accounts from the same IP voting on the same comment",
    )
    same_ip_vote_duration = models.PositiveIntegerField(
        default=0,
        help_text="Seconds before the same IP can vote again on a comment (0 = forever)",
    )
    restricted_words = models.JSONField(
        default=list,
        blank=True,
        help_text="List of restricted word patterns (supports * wildcards)",
    )
    disable_fancy_text_formatting = models.BooleanField(
        default=False,
        help_text="Disable SmartyPants typographic replacements in Markdown rendering",
    )
    emoji_enabled = models.BooleanField(default=False)
    simple_view = models.BooleanField(default=False)
    email_notifications = models.BooleanField(default=True)
    admin_email = models.EmailField(blank=True)
    max_image_size = models.PositiveIntegerField(
        default=5 * 1024 * 1024,
        help_text="Maximum uploaded image size in bytes (0 disables uploads; default 5MB)",
    )
    notify_admin_email = models.BooleanField(
        default=False,
        help_text="Send email notification to admin_email on new comments",
    )
    notify_webhook_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="Webhook URL to POST JSON notifications on new comments",
    )
    notify_webhook_headers = models.JSONField(
        default=dict,
        blank=True,
        help_text="Optional HTTP headers dict for webhook notifications",
    )
    notify_slack_webhook_url = models.URLField(
        max_length=500,
        blank=True,
        help_text="Slack incoming webhook URL for admin comment notifications",
    )

    # Styling
    default_theme = models.CharField(
        max_length=20,
        choices=[("light", "Light"), ("dark", "Dark"), ("auto", "Auto")],
        default="light",
    )
    custom_css = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Comment Site"
        verbose_name_plural = "Comment Sites"
        ordering = ["name"]

    def __str__(self):
        return self.name or self.domain

    @property
    def effective_site_id(self) -> str:
        """Canonical Remark42 site_id."""
        return self.site_id or self.api_key

    def save(self, *args, **kwargs):
        if not self.api_key:
            self.api_key = secrets.token_urlsafe(32)
        if not self.site_id:
            self.site_id = self.api_key
        # Auto-add domain to allowed_domains if not present
        if self.domain and self.domain not in self.allowed_domains:
            self.allowed_domains = [self.domain] + list(self.allowed_domains)
        super().save(*args, **kwargs)

    @classmethod
    def resolve(cls, site_identifier: str):
        """Find an active CommentSite by site_id or api_key."""
        if not site_identifier:
            return None
        return cls.objects.filter(
            Q(site_id=site_identifier) | Q(api_key=site_identifier),
            is_active=True,
        ).first()

    def is_domain_allowed(self, origin: str) -> bool:
        """Check if origin matches allowed domains."""
        if not origin:
            return False

        parsed = urlparse(origin)
        domain = parsed.netloc or parsed.path

        # Remove port if present
        if ":" in domain:
            domain = domain.split(":")[0]

        for pattern in self.allowed_domains:
            if fnmatch.fnmatch(domain, pattern):
                return True
        return False

    def get_auth_providers(self) -> list[str]:
        """Return auth provider list in Remark42 format."""
        providers: list[str] = []
        for p in self.enabled_oauth_providers:
            normalized = "twitter" if p == "twitter_oauth2" else p
            if normalized not in providers:
                providers.append(normalized)
        if "email" not in providers:
            providers.append("email")
        if self.anonymous_comments_enabled and "anonymous" not in providers:
            providers.append("anonymous")
        return providers

    def get_remark42_config(self, admin_ids: list[str] | None = None) -> dict:
        """Return exact Remark42 /api/v1/config response payload."""
        return {
            "version": getattr(settings, "PYREMARK42_VERSION", "0.2.0"),
            "edit_duration": self.edit_duration,
            "admin_edit": self.admin_edit,
            "min_comment_size": self.min_comment_size,
            "max_comment_size": self.max_comment_size,
            "admins": list(admin_ids) if admin_ids is not None else [],
            "admin_email": self.admin_email,
            "auth_providers": self.get_auth_providers(),
            "anon_vote": self.anon_vote,
            "low_score": self.low_score,
            "critical_score": self.critical_score,
            "positive_score": self.positive_score,
            "readonly_age": self.auto_close_days,
            "max_image_size": self.max_image_size,
            "email_notifications": self.email_notifications,
            "telegram_notifications": False,
            "emoji_enabled": self.emoji_enabled,
            "simple_view": self.simple_view,
            "send_jwt_header": getattr(settings, "PYREMARK42_SEND_JWT_HEADER", False),
            "subscribers_only": False,
        }

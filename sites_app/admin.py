from django.contrib import admin
from django.utils.html import format_html

from .models import CommentSite


@admin.register(CommentSite)
class CommentSiteAdmin(admin.ModelAdmin):
    list_display = [
        "name",
        "site_id",
        "domain",
        "is_active",
        "anonymous_comments_enabled",
        "page_count",
        "comment_count",
        "created_at",
    ]
    list_filter = ["is_active", "anonymous_comments_enabled", "moderation_enabled"]
    search_fields = ["name", "site_id", "domain", "api_key"]
    readonly_fields = ["api_key", "created_at", "updated_at", "get_embed_code"]

    fieldsets = (
        (
            "Site Information",
            {"fields": ("name", "site_id", "domain", "api_key", "is_active", "admin_email")},
        ),
        (
            "Allowed Domains",
            {
                "fields": ("allowed_domains",),
                "description": "List of domains allowed to embed comments. Supports wildcards.",
            },
        ),
        (
            "Features & Auth",
            {
                "fields": (
                    "anonymous_comments_enabled",
                    "enabled_oauth_providers",
                    "require_email_verification",
                    "moderation_enabled",
                    "auto_approve_authenticated",
                    "email_notifications",
                    "max_image_size",
                    "notify_admin_email",
                    "notify_webhook_url",
                    "notify_webhook_headers",
                    "notify_slack_webhook_url",
                )
            },
        ),
        (
            "Commenting & Voting Rules",
            {
                "fields": (
                    "edit_duration",
                    "admin_edit",
                    "min_comment_size",
                    "max_comment_size",
                    "max_thread_level",
                    "auto_close_days",
                    "anon_vote",
                    "low_score",
                    "critical_score",
                    "positive_score",
                    "max_votes",
                    "restrict_same_ip_votes",
                    "same_ip_vote_duration",
                    "restricted_words",
                    "disable_fancy_text_formatting",
                )
            },
        ),
        (
            "Appearance & Embed",
            {
                "fields": (
                    "default_theme",
                    "simple_view",
                    "emoji_enabled",
                    "custom_css",
                    "get_embed_code",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Timestamps",
            {"fields": ("created_at", "updated_at"), "classes": ("collapse",)},
        ),
    )

    @admin.display(description="Pages")
    def page_count(self, obj):
        return obj.pages.count()

    @admin.display(description="Comments")
    def comment_count(self, obj):
        from comments.models import PyRemark42Comment

        return PyRemark42Comment.objects.filter(page__site=obj).count()

    @admin.display(description="Embed Code")
    def get_embed_code(self, obj):
        return format_html(
            '<pre style="background:#f5f5f5;padding:10px;font-size:12px;">'
            '&lt;div id="remark42"&gt;&lt;/div&gt;\n'
            "&lt;script&gt;\n"
            "  var remark_config = {{\n"
            '    host: "{host}",\n'
            '    site_id: "{site_id}",\n'
            "    url: window.location.href\n"
            "  }};\n"
            "&lt;/script&gt;\n"
            '&lt;script src="{host}/web/embed.js" async&gt;&lt;/script&gt;'
            "</pre>",
            host="YOUR_PYREMARK42_HOST",
            site_id=obj.effective_site_id,
        )

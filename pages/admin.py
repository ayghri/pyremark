from django.contrib import admin
from django.utils.html import format_html

from .models import Page


@admin.register(Page)
class PageAdmin(admin.ModelAdmin):
    list_display = [
        "title_display",
        "site",
        "comments_enabled",
        "read_only",
        "comment_count",
        "last_comment_at",
        "is_open_display",
    ]
    list_filter = ["site", "comments_enabled", "read_only", "auto_closed"]
    search_fields = ["url", "title"]
    readonly_fields = [
        "url_hash",
        "comment_count",
        "first_comment_at",
        "last_comment_at",
        "created_at",
        "updated_at",
    ]
    actions = ["enable_comments", "disable_comments", "close_comments"]

    fieldsets = (
        (
            "Page",
            {"fields": ("site", "url", "title")},
        ),
        (
            "Settings",
            {"fields": ("comments_enabled", "read_only", "anonymous_comments_enabled")},
        ),
        (
            "Status",
            {"fields": ("auto_closed", "closed_at")},
        ),
        (
            "Statistics",
            {
                "fields": (
                    "comment_count",
                    "first_comment_at",
                    "last_comment_at",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "Metadata",
            {
                "fields": ("url_hash", "created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(description="Page")
    def title_display(self, obj):
        url = obj.url[:80] + "..." if len(obj.url) > 80 else obj.url
        display = obj.title or url
        return format_html('<a href="{}" target="_blank">{}</a>', obj.url, display)

    @admin.display(description="Status")
    def is_open_display(self, obj):
        if obj.is_open:
            return format_html('<span style="color:{};">{}</span>', "green", "Open")
        return format_html('<span style="color:{};">{}</span>', "red", "Read-only")

    @admin.action(description="Enable comments")
    def enable_comments(self, request, queryset):
        queryset.update(comments_enabled=True, read_only=False, auto_closed=False)
        self.message_user(request, f"Enabled comments on {queryset.count()} pages.")

    @admin.action(description="Disable comments")
    def disable_comments(self, request, queryset):
        queryset.update(comments_enabled=False, read_only=True)
        self.message_user(request, f"Disabled comments on {queryset.count()} pages.")

    @admin.action(description="Close comments (permanent)")
    def close_comments(self, request, queryset):
        from django.utils import timezone

        queryset.update(auto_closed=True, read_only=True, closed_at=timezone.now())
        self.message_user(request, f"Closed comments on {queryset.count()} pages.")

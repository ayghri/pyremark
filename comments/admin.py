from django.contrib import admin
from django.utils.html import format_html

from .models import CommentVote, PyRemark42Comment, SiteUserStatus, UploadedImage


@admin.register(PyRemark42Comment)
class PyRemark42CommentAdmin(admin.ModelAdmin):
    list_display = [
        "comment_preview",
        "commenter_display_name",
        "page_link",
        "submit_date",
        "is_public",
        "is_pinned",
        "is_removed",
        "is_deleted",
        "votes_display",
        "flag_count",
    ]
    list_filter = [
        "is_public",
        "is_pinned",
        "is_removed",
        "is_deleted",
        "page__site",
        "submit_date",
    ]
    search_fields = ["comment", "orig", "user_name", "user_email", "anonymous_name", "author_id"]
    readonly_fields = [
        "submit_date",
        "ip_address",
        "ip_hash",
        "edit_count",
        "last_edited_at",
        "deleted_at",
        "deleted_by",
    ]
    actions = [
        "approve_comments",
        "unapprove_comments",
        "remove_comments",
        "mark_as_spam",
        "restore_deleted",
    ]
    raw_id_fields = ["page", "user"]

    fieldsets = (
        (
            "Comment",
            {
                "fields": (
                    "comment",
                    "orig",
                    "page",
                    "post_title",
                    "user",
                    "author_id",
                    "user_name",
                    "user_email",
                )
            },
        ),
        (
            "Anonymous Info",
            {"fields": ("anonymous_name", "anonymous_session_key")},
        ),
        (
            "Status",
            {"fields": ("is_public", "is_pinned", "is_removed", "is_deleted", "moderation_reason")},
        ),
        (
            "Votes & Flags",
            {"fields": ("score", "controversy", "like_count", "dislike_count", "flag_count")},
        ),
        (
            "Threading",
            {"fields": ("parent_id", "level", "order")},
        ),
        (
            "Metadata",
            {
                "fields": (
                    "submit_date",
                    "ip_address",
                    "ip_hash",
                    "user_agent",
                    "edit_count",
                    "last_edited_at",
                    "edit_summary",
                    "deleted_at",
                    "deleted_by",
                ),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(description="Comment")
    def comment_preview(self, obj):
        text = obj.orig or obj.comment
        return text[:100] + "..." if len(text) > 100 else text

    @admin.display(description="Page")
    def page_link(self, obj):
        if obj.page:
            return format_html(
                '<a href="{}" target="_blank">{}</a>',
                obj.page.url,
                obj.page.title[:30] if obj.page.title else "View Page",
            )
        return "-"

    @admin.display(description="Votes")
    def votes_display(self, obj):
        return format_html(
            '<span style="color:green;">+{}</span> / <span style="color:red;">-{}</span> ({})',
            obj.like_count,
            obj.dislike_count,
            obj.score,
        )

    def _update_affected_pages(self, queryset):
        pages = {c.page for c in queryset.select_related("page") if c.page}
        for page in pages:
            page.update_comment_count()

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if obj.page:
            obj.page.update_comment_count()

    def delete_model(self, request, obj):
        page = obj.page
        super().delete_model(request, obj)
        if page:
            page.update_comment_count()

    def delete_queryset(self, request, queryset):
        pages = {c.page for c in queryset.select_related("page") if c.page}
        super().delete_queryset(request, queryset)
        for page in pages:
            page.update_comment_count()

    @admin.action(description="Unapprove selected comments")
    def unapprove_comments(self, request, queryset):
        count = queryset.count()
        queryset.update(is_public=False)
        self._update_affected_pages(queryset)
        self.message_user(request, f"Unapproved {count} comments.")

    @admin.action(description="Approve selected comments")
    def approve_comments(self, request, queryset):
        count = queryset.count()

        from comments.notifications import send_reply_notification

        for comment in queryset.select_related("page"):
            if comment.parent_id:
                try:
                    parent = PyRemark42Comment.objects.get(id=comment.parent_id)
                    if parent.followup:
                        comment.is_public = True
                        comment.is_removed = False
                        comment.save(update_fields=["is_public", "is_removed"])
                        send_reply_notification(parent, comment)
                except PyRemark42Comment.DoesNotExist:
                    pass

        queryset.update(is_public=True, is_removed=False)
        self._update_affected_pages(queryset)
        self.message_user(request, f"Approved {count} comments.")

    @admin.action(description="Remove selected comments")
    def remove_comments(self, request, queryset):
        count = queryset.count()
        queryset.update(is_removed=True)
        self._update_affected_pages(queryset)
        self.message_user(request, f"Removed {count} comments.")

    @admin.action(description="Mark as spam")
    def mark_as_spam(self, request, queryset):
        count = queryset.count()
        queryset.update(is_removed=True, moderation_reason="Marked as spam")
        self._update_affected_pages(queryset)
        self.message_user(request, f"Marked {count} comments as spam.")

    @admin.action(description="Restore deleted comments")
    def restore_deleted(self, request, queryset):
        count = queryset.count()
        queryset.update(is_deleted=False, deleted_at=None, deleted_by=None)
        self._update_affected_pages(queryset)
        self.message_user(request, f"Restored {count} comments.")


@admin.register(CommentVote)
class CommentVoteAdmin(admin.ModelAdmin):
    list_display = ["comment", "voter_id", "vote", "created_at"]
    list_filter = ["vote", "created_at"]
    search_fields = ["voter_id", "ip_hash"]


@admin.register(SiteUserStatus)
class SiteUserStatusAdmin(admin.ModelAdmin):
    list_display = [
        "site",
        "user_id",
        "user_name",
        "is_verified",
        "is_blocked",
        "blocked_until",
        "email_subscription",
    ]
    list_filter = ["site", "is_verified", "is_blocked"]
    search_fields = ["user_id", "user_name", "email_subscription"]


@admin.register(UploadedImage)
class UploadedImageAdmin(admin.ModelAdmin):
    list_display = ["picture_key", "site", "user_id", "content_type", "size", "created_at"]
    list_filter = ["site", "content_type"]
    search_fields = ["user_id", "user_hash", "image_id"]

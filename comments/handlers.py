"""Signal handlers for the comments app."""


def on_comment_posted(sender, comment, request, **kwargs):
    """Handle comment_was_posted signal from django-comments.

    Dispatches:
    - Reply email notification to the parent comment author (if subscribed via
      SiteUserStatus.email_subscription or XtdComment.followup).
    - Admin notifications (email, webhook, Slack) when configured on CommentSite.
    """
    if not comment.is_public or comment.is_deleted:
        return

    from comments.notifications import send_admin_notifications, send_reply_notification

    send_admin_notifications(comment)

    if not comment.parent_id or comment.parent_id == comment.id:
        return

    try:
        parent = sender.objects.select_related("page", "page__site", "user").get(
            id=comment.parent_id
        )
    except sender.DoesNotExist:
        return

    send_reply_notification(parent, comment)

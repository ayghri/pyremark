"""User reply and admin notifications (Email, Webhook, Slack).

Mirrors remark42/backend/app/notify/ using Django's mail backend and requests.
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import requests
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

from authentication.tokens import make_unsubscribe_token
from comments.models import SiteUserStatus
from comments.services.rss import UI_COMMENT_ANCHOR, comment_snippet

logger = logging.getLogger(__name__)


def _site_base_url() -> str:
    return (getattr(settings, "PYREMARK42_URL", "") or "http://localhost:8000").rstrip("/")


def send_reply_notification(parent_comment, reply_comment) -> bool:
    """Send email notification when someone replies to a subscribed user's comment."""
    if not reply_comment.is_public or reply_comment.is_deleted:
        return False

    page = parent_comment.page
    site = page.site if page else None
    if site and not site.email_notifications:
        return False

    # Look up site-level Remark42 email subscription first, fall back to comment.followup
    recipient_email = ""
    recipient_name = parent_comment.commenter_display_name
    unsubscribe_url = ""

    if site:
        st = SiteUserStatus.objects.filter(
            site=site, user_id=parent_comment.effective_author_id
        ).first()
        if st and st.email_subscription:
            recipient_email = st.email_subscription
            tkn = make_unsubscribe_token(
                parent_comment.effective_author_id,
                recipient_email,
                site.effective_site_id,
            )
            unsubscribe_url = (
                f"{_site_base_url()}/email/unsubscribe.html"
                f"?site={quote(site.effective_site_id)}&tkn={tkn}"
            )

    if not recipient_email and parent_comment.followup:
        if parent_comment.user and parent_comment.user.email:
            recipient_email = parent_comment.user.email
        elif parent_comment.user_email:
            recipient_email = parent_comment.user_email

    if not recipient_email:
        return False

    # Don't notify yourself
    if reply_comment.effective_author_id == parent_comment.effective_author_id:
        return False
    if reply_comment.user and reply_comment.user.email == recipient_email:
        return False
    if reply_comment.user_email and reply_comment.user_email == recipient_email:
        return False

    page_title = page.title if page else "the page"
    page_url = f"{page.url}{UI_COMMENT_ANCHOR}{reply_comment.id}" if page else ""
    replier_name = reply_comment.commenter_display_name

    subject = f"New reply to your comment on {page_title}"
    context = {
        "recipient_name": recipient_name,
        "replier_name": replier_name,
        "original_comment": comment_snippet(parent_comment.comment, 200),
        "reply_content": comment_snippet(reply_comment.comment, 500),
        "page_title": page_title,
        "page_url": page_url,
        "unsubscribe_url": unsubscribe_url,
    }

    try:
        html_message = render_to_string("comments/email/reply_notification.html", context)
        plain_message = render_to_string("comments/email/reply_notification.txt", context)
        if unsubscribe_url:
            plain_message += f"\n\nUnsubscribe: {unsubscribe_url}\n"
    except Exception:
        plain_message = (
            f"Hi {recipient_name},\n\n"
            f'{replier_name} replied to your comment on "{page_title}":\n\n'
            f'"{context["reply_content"]}"\n\n'
            f"View: {page_url}\n"
        )
        if unsubscribe_url:
            plain_message += f"\nUnsubscribe: {unsubscribe_url}\n"
        html_message = None

    try:
        send_mail(
            subject=subject,
            message=plain_message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient_email],
            html_message=html_message,
        )
        return True
    except Exception:
        logger.exception("Failed sending reply notification to %s", recipient_email)
        return False


def send_admin_notifications(comment) -> dict[str, bool]:
    """Dispatch configured admin notifications (email, webhook, Slack) for a new comment."""
    results: dict[str, bool] = {}
    if not comment.is_public or comment.is_deleted or comment.imported:
        return results

    page = comment.page
    site = page.site if page else None
    if not site:
        return results

    comment_url = f"{page.url}{UI_COMMENT_ANCHOR}{comment.id}"
    author = comment.commenter_display_name
    plain_text = comment_snippet(comment.comment, 500)
    post_title = comment.post_title or page.title or page.url

    # 1. Admin email
    if site.notify_admin_email and site.admin_email:
        try:
            send_mail(
                subject=f"New comment on {post_title} by {author}",
                message=f"{author} commented on {post_title}:\n\n{plain_text}\n\n{comment_url}\n",
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[site.admin_email],
            )
            results["email"] = True
        except Exception:
            logger.exception("Admin email notification failed")
            results["email"] = False

    # 2. Webhook POST
    if site.notify_webhook_url:
        headers = {"Content-Type": "application/json"}
        if isinstance(site.notify_webhook_headers, dict):
            headers.update({str(k): str(v) for k, v in site.notify_webhook_headers.items()})
        payload = {
            "id": str(comment.id),
            "site": site.effective_site_id,
            "url": comment_url,
            "title": post_title,
            "user": author,
            "user_id": comment.effective_author_id,
            "text": comment.comment,
            "orig": comment.orig,
        }
        try:
            resp = requests.post(site.notify_webhook_url, json=payload, headers=headers, timeout=5)
            results["webhook"] = resp.ok
        except Exception:
            logger.exception("Admin webhook notification failed")
            results["webhook"] = False

    # 3. Slack incoming webhook
    if site.notify_slack_webhook_url:
        escaped = (
            (comment.orig or plain_text)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        slack_payload = {
            "text": f"New comment from {author}",
            "attachments": [
                {
                    "title": f"↦ {post_title}",
                    "title_link": comment_url,
                    "text": escaped,
                }
            ],
        }
        try:
            resp = requests.post(site.notify_slack_webhook_url, json=slack_payload, timeout=5)
            results["slack"] = resp.ok
        except Exception:
            logger.exception("Admin Slack notification failed")
            results["slack"] = False

    return results

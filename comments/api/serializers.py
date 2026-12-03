"""Remark42-compatible serialization helpers for comments, users, and posts."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from authentication.tokens import Remark42User
from comments.models import CommentVote, PyRemark42Comment, SiteUserStatus
from comments.services.formatting import sanitize_text


def _iso_utc(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.isoformat().replace("+00:00", "Z")


def serialize_comment(
    comment: PyRemark42Comment,
    *,
    viewer: Remark42User | None = None,
    user_votes: dict[int, int] | None = None,
    user_statuses: dict[str, SiteUserStatus] | None = None,
    admin_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Serialize a PyRemark42Comment into Remark42's exact JSON Comment shape."""
    site = comment.page.site if comment.page else None
    site_id = site.effective_site_id if site else ""
    url = comment.page.url if comment.page else ""
    author_id = comment.effective_author_id
    is_viewer_admin = bool(viewer and viewer.admin)

    status_obj = (user_statuses or {}).get(author_id)
    is_blocked = bool(status_obj and status_obj.is_currently_blocked)
    is_verified = bool(status_obj and status_obj.is_verified)
    is_author_admin = bool(
        (comment.user and (comment.user.is_staff or comment.user.is_superuser))
        or (admin_ids and author_id in admin_ids)
    )

    user_dict: dict[str, Any] = {
        "name": comment.commenter_display_name,
        "id": author_id,
        "picture": comment.author_picture,
        "admin": is_author_admin,
    }
    if is_viewer_admin and comment.ip_hash:
        user_dict["ip"] = comment.ip_hash
    if is_blocked:
        user_dict["block"] = True
    if is_verified:
        user_dict["verified"] = True

    is_deleted = bool(comment.is_deleted or comment.is_removed)
    vote_val = 0
    if not is_deleted and user_votes is not None:
        vote_val = user_votes.get(comment.id, 0)

    data: dict[str, Any] = {
        "id": str(comment.id),
        "pid": comment.remark_parent_id,
        "text": "" if is_deleted else comment.comment,
        "user": user_dict,
        "locator": {
            "site": site_id,
            "url": url,
        },
        "score": 0 if is_deleted else comment.score,
        "vote": vote_val,
        "time": _iso_utc(comment.submit_date),
    }

    if not is_deleted:
        orig_text = comment.orig if comment.orig else comment.comment
        if orig_text:
            data["orig"] = orig_text
        if comment.controversy:
            data["controversy"] = comment.controversy
        if comment.last_edited_at:
            data["edit"] = {
                "time": _iso_utc(comment.last_edited_at),
                "summary": sanitize_text(comment.edit_summary),
            }
        if comment.is_pinned:
            data["pin"] = True
        if not comment.is_public:
            data["pending"] = True
        title = comment.post_title or (comment.page.title if comment.page else "")
        if title:
            data["title"] = title
    else:
        data["delete"] = True

    return data


def build_comment_envelopes(
    comments: list[PyRemark42Comment],
    *,
    site,
    viewer: Remark42User | None = None,
    admin_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Batch-load votes & user statuses and build envelopes for tree/plain rendering."""
    if not comments:
        return []

    comment_ids = [c.id for c in comments]
    author_ids = {c.effective_author_id for c in comments}

    user_votes: dict[int, int] = {}
    if viewer is not None:
        for cid, v in CommentVote.objects.filter(
            comment_id__in=comment_ids, voter_id=viewer.id
        ).values_list("comment_id", "vote"):
            user_votes[cid] = v

    user_statuses: dict[str, SiteUserStatus] = {}
    if site is not None and author_ids:
        for st in SiteUserStatus.objects.filter(site=site, user_id__in=author_ids):
            user_statuses[st.user_id] = st

    envelopes: list[dict[str, Any]] = []
    for c in comments:
        data = serialize_comment(
            c,
            viewer=viewer,
            user_votes=user_votes,
            user_statuses=user_statuses,
            admin_ids=admin_ids,
        )
        envelopes.append(
            {
                "data": data,
                "_id": str(c.id),
                "_pid": c.remark_parent_id,
                "_ts": c.submit_date,
                "_score": 0 if (c.is_deleted or c.is_removed) else c.score,
                "_controversy": 0.0 if (c.is_deleted or c.is_removed) else c.controversy,
                "_deleted": bool(c.is_deleted or c.is_removed),
                "_pin": bool(c.is_pinned and not c.is_deleted and not c.is_removed),
            }
        )
    return envelopes

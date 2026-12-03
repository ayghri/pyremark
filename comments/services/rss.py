"""RSS feed generation using Django's built-in feedgenerator.

Mirrors remark42/backend/app/rest/api/rss.go.
"""

from __future__ import annotations

import html
import re

import nh3
from django.utils.feedgenerator import Rss201rev2Feed

MAX_RSS_ITEMS = 20
MAX_REPLY_DAYS = 31
UI_COMMENT_ANCHOR = "#remark42__comment-"


def comment_snippet(comment_html: str, limit: int = 300) -> str:
    """Return plain-text HTML-escaped snippet of comment_html up to `limit` characters."""
    if limit <= 0:
        limit = 200
    # Add space after block tags so adjacent paragraphs don't glue together
    spaced = re.sub(
        r"</?(?:p|br|div|li|ul|ol|blockquote|h[1-6]|pre|hr|tr|td|th)\b[^>]*>", " ", comment_html
    )
    plain = html.unescape(nh3.clean(spaced, tags=set()))
    plain = " ".join(plain.split())
    if len(plain) < limit:
        return html.escape(plain)
    cut = plain[:limit]
    last_space = cut.rfind(" ")
    if last_space > 0:
        return html.escape(cut[:last_space]) + " ..."
    return html.escape(cut) + "..."


def build_rss_feed(
    *,
    link: str,
    description: str,
    comments: list,
    parent_map: dict[int, object] | None = None,
) -> str:
    """Build an RSS 2.0 XML document for a list of PyRemark42Comment objects."""
    feed = Rss201rev2Feed(
        title="Remark42 comments",
        link=link or "/",
        description=description or "comment updates",
        language="en",
    )

    parents = parent_map or {}
    for c in comments[:MAX_RSS_ITEMS]:
        author_name = c.commenter_display_name
        item_title = author_name
        item_desc = c.comment

        if c.remark_parent_id:
            parent = parents.get(c.parent_id)
            if parent is not None:
                item_title = f"{author_name} > {parent.commenter_display_name}"
                snippet = comment_snippet(parent.comment, 300)
                item_desc = f"{item_desc}<blockquote><p>{snippet}</p></blockquote>"

        post_title = c.post_title or (c.page.title if c.page else "")
        if post_title:
            item_title = f"{item_title}, {post_title}"

        post_url = c.page.url if c.page else ""
        item_link = f"{post_url}{UI_COMMENT_ANCHOR}{c.id}"

        feed.add_item(
            title=item_title,
            link=item_link,
            description=item_desc,
            author_name=author_name,
            pubdate=c.submit_date,
            unique_id=str(c.id),
            unique_id_is_permalink=False,
        )

    return feed.writeString("utf-8")

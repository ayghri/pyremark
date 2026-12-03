"""Remark42-compatible RSS feed views mounted at /api/v1/rss/*."""

from __future__ import annotations

import datetime

from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from comments.api.throttling import OpenRouteThrottle
from comments.api.views import _resolve_site
from comments.models import PyRemark42Comment
from comments.services import errors
from comments.services.formatting import sanitize_url
from comments.services.rss import MAX_REPLY_DAYS, MAX_RSS_ITEMS, build_rss_feed
from comments.services.tree import filter_publicly_reachable_comments
from pages.models import Page


def _parent_map_for(comments: list[PyRemark42Comment]) -> dict[int, PyRemark42Comment]:
    pids = {c.parent_id for c in comments if c.remark_parent_id}
    if not pids:
        return {}
    return {p.id: p for p in PyRemark42Comment.objects.select_related("user").filter(id__in=pids)}


def _xml_response(xml_str: str) -> HttpResponse:
    return HttpResponse(
        xml_str, status=status.HTTP_200_OK, content_type="application/xml; charset=utf-8"
    )


class RSSPostView(APIView):
    """GET /api/v1/rss/post?site=<site_id>&url=<post_url>"""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err

        url = request.GET.get("url", "").strip()
        page = Page.get_for_url(site, url) or Page.get_for_url(site, sanitize_url(url))
        if not page:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"post {url!r} not found",
                "can't find comments",
                errors.ERR_POST_NOT_FOUND,
            )

        comments = filter_publicly_reachable_comments(
            list(
                PyRemark42Comment.objects.select_related("page", "user")
                .filter(page=page, is_public=True, is_deleted=False, is_removed=False)
                .order_by("-submit_date")
            )
        )[:MAX_RSS_ITEMS]
        xml_str = build_rss_feed(
            link=page.url,
            description=f"post comments for {page.url}",
            comments=comments,
            parent_map=_parent_map_for(comments),
        )
        return _xml_response(xml_str)


class RSSSiteView(APIView):
    """GET /api/v1/rss/site?site=<site_id>"""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err

        comments = filter_publicly_reachable_comments(
            list(
                PyRemark42Comment.objects.select_related("page", "user")
                .filter(page__site=site, is_public=True, is_deleted=False, is_removed=False)
                .order_by("-submit_date")
            )
        )[:MAX_RSS_ITEMS]
        xml_str = build_rss_feed(
            link=f"https://{site.domain}",
            description=f"site comment for {site.effective_site_id}",
            comments=comments,
            parent_map=_parent_map_for(comments),
        )
        return _xml_response(xml_str)


class RSSRepliesView(APIView):
    """GET /api/v1/rss/reply?site=<site_id>&user=<user_id>"""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err

        user_id = request.GET.get("user", "").strip()
        if not user_id:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "user parameter required",
                "can't get replies",
                errors.ERR_SITE_NOT_FOUND,
            )

        user_comments = PyRemark42Comment.objects.filter(
            page__site=site, author_id=user_id
        ).values_list("id", "user_name")
        user_comment_ids = [cid for cid, _ in user_comments]
        user_name = next((n for _, n in user_comments if n), user_id)

        since = timezone.now() - datetime.timedelta(days=MAX_REPLY_DAYS)
        replies = filter_publicly_reachable_comments(
            list(
                PyRemark42Comment.objects.select_related("page", "user")
                .filter(
                    page__site=site,
                    parent_id__in=user_comment_ids,
                    is_public=True,
                    is_deleted=False,
                    is_removed=False,
                    submit_date__gte=since,
                )
                .exclude(author_id=user_id)
                .order_by("-submit_date")
            )
        )[:MAX_RSS_ITEMS]

        xml_str = build_rss_feed(
            link=f"https://{site.domain}",
            description=f"replies to {user_name}",
            comments=replies,
            parent_map=_parent_map_for(replies),
        )
        return _xml_response(xml_str)

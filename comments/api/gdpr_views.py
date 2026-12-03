"""GDPR (userdata export, deleteme) and extended admin user/title endpoints."""

from __future__ import annotations

import gzip
import json
from urllib.parse import quote

from django.conf import settings
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.tokens import (
    make_deleteme_token,
    parse_deleteme_token,
)
from comments.api.serializers import build_comment_envelopes, serialize_comment
from comments.api.throttling import AdminRouteThrottle, UpdateRouteThrottle
from comments.api.views import (
    _get_site_admin_ids,
    _parse_go_duration,
    _require_auth,
    _resolve_site,
)
from comments.models import PyRemark42Comment, SiteUserStatus, UploadedImage
from comments.services import errors
from comments.services.formatting import sanitize_url
from comments.services.title import fetch_page_title
from sites_app.models import CommentSite


def _hard_delete_user_data(site: CommentSite, user_id: str) -> None:
    """Hard-delete all comments, user status details, and uploaded images for user on site."""
    affected_pages = set()
    for c in PyRemark42Comment.objects.select_related("page").filter(
        page__site=site, author_id=user_id
    ):
        c.hard_delete()
        if c.page:
            affected_pages.add(c.page)

    for page in affected_pages:
        page.update_comment_count()

    SiteUserStatus.objects.filter(site=site, user_id=user_id).delete()

    for img in UploadedImage.objects.filter(site=site, user_id=user_id):
        if img.file:
            img.file.delete(save=False)
        img.delete()


class UserDataExportView(APIView):
    """GET /api/v1/userdata?site=<site_id> — GDPR gzipped JSON export of user's own data."""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site)
        if auth_err:
            return auth_err

        comments = list(
            PyRemark42Comment.objects.select_related("page", "page__site", "user")
            .filter(page__site=site, author_id=user.id)
            .order_by("-submit_date")[:10000]
        )
        envelopes = build_comment_envelopes(
            comments, site=site, viewer=user, admin_ids=_get_site_admin_ids()
        )

        payload: dict = {"info": user.to_dict()}
        st = SiteUserStatus.objects.filter(site=site, user_id=user.id).first()
        if st and st.email_subscription:
            payload["details"] = {"email": st.email_subscription}
        payload["comments"] = [e["data"] for e in envelopes]

        raw_json = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        gz_bytes = gzip.compress(raw_json)

        today = timezone.now().strftime("%Y%m%d")
        filename = f"{site.effective_site_id}-{user.id}-{today}.json.gz"
        resp = HttpResponse(gz_bytes, content_type="application/gzip")
        resp["Content-Disposition"] = f"attachment;filename={filename}"
        resp["Content-Length"] = str(len(gz_bytes))
        return resp


class DeleteMeRequestView(APIView):
    """POST /api/v1/deleteme?site=<site_id> — generate signed GDPR deletion request link."""

    permission_classes = [AllowAny]
    throttle_classes = [UpdateRouteThrottle]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err

        tkn = make_deleteme_token(user, site.effective_site_id)
        base_url = getattr(settings, "PYREMARK42_URL", "").rstrip("/") or (
            f"{request.scheme}://{request.get_host()}"
        )
        link = f"{base_url}/web/deleteme.html?site_id={quote(site.effective_site_id)}&token={tkn}"
        return Response(
            {
                "site": site.effective_site_id,
                "user_id": user.id,
                "token": tkn,
                "link": link,
            }
        )


class AdminDeleteMeView(APIView):
    """GET /api/v1/admin/deleteme?token=<jwt>&site=<site_id> — approve GDPR user deletion."""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def head(self, request):
        """Reject HEAD on side-effecting GET route (Remark42 rejectHead parity)."""
        resp = Response(
            {"error": "method not allowed", "details": "HEAD is not allowed on this endpoint"},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )
        resp["Allow"] = "GET"
        return resp

    def get(self, request):
        token_str = request.GET.get("token", "").strip()
        claims = parse_deleteme_token(token_str)
        if not claims:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "invalid or expired delete_me token",
                "can't use provided token",
                errors.ERR_NO_ACCESS,
            )

        aud = claims.get("aud") or []
        if len(aud) != 1 or not aud[0]:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid token audience",
                "can't process token",
                errors.ERR_ACTION_REJECTED,
            )
        token_site_id = aud[0]

        query_site = request.GET.get("site", "").strip()
        if query_site and query_site != token_site_id:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                f"token site {token_site_id!r}, request site {query_site!r}",
                "can't use provided token for this site",
                errors.ERR_NO_ACCESS,
            )

        site = CommentSite.resolve(token_site_id)
        if not site:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"site {token_site_id!r} not found",
                "can't find site",
                errors.ERR_SITE_NOT_FOUND,
            )

        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        target_user_id = claims["user"].get("id", "")
        _hard_delete_user_data(site, target_user_id)
        return Response({"user_id": target_user_id, "site_id": [token_site_id]})


class AdminUserView(APIView):
    """GET/PUT/DELETE /api/v1/admin/user/<user_id>?site=<site_id>

    - GET: return user info from latest non-deleted comment with block/verified flags
    - PUT: block (block=1&ttl=...) or unblock (block=0) user
    - DELETE: hard-delete all comments, details, and uploaded pictures of user
    """

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def get(self, request, user_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        admin_user, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        latest = (
            PyRemark42Comment.objects.select_related("page", "page__site", "user")
            .filter(page__site=site, author_id=user_id, is_deleted=False, is_removed=False)
            .order_by("-submit_date")
            .first()
        )
        if not latest:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"no comments for user {user_id}",
                "can't get user info",
                errors.ERR_INTERNAL,
            )

        statuses = {
            st.user_id: st for st in SiteUserStatus.objects.filter(site=site, user_id=user_id)
        }
        serialized = serialize_comment(
            latest,
            viewer=admin_user,
            user_statuses=statuses,
            admin_ids=_get_site_admin_ids(),
        )
        return Response(serialized["user"])

    def put(self, request, user_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        admin_user, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        block_status = request.GET.get("block") == "1"
        ttl_raw = request.GET.get("ttl", "")
        try:
            ttl = _parse_go_duration(ttl_raw)
        except ValueError as exc:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                str(exc),
                "invalid ttl",
                errors.ERR_DECODE,
            )

        blocked_until = (timezone.now() + ttl) if (block_status and ttl is not None) else None
        latest_comment = (
            PyRemark42Comment.objects.filter(page__site=site, author_id=user_id)
            .order_by("-submit_date")
            .first()
        )
        user_name = latest_comment.commenter_display_name if latest_comment else ""

        SiteUserStatus.objects.update_or_create(
            site=site,
            user_id=user_id,
            defaults={
                "user_name": user_name,
                "is_blocked": block_status,
                "blocked_until": blocked_until,
            },
        )

        # Permanent block soft-deletes user's comments (matching Remark42)
        if block_status and ttl is None:
            affected_pages = set()
            for c in PyRemark42Comment.objects.select_related("page").filter(
                page__site=site, author_id=user_id, is_deleted=False
            ):
                c.soft_delete(user=admin_user.django_user)
                if c.page:
                    affected_pages.add(c.page)
            for p in affected_pages:
                p.update_comment_count()

        return Response(
            {
                "user_id": user_id,
                "site_id": site.effective_site_id,
                "block": block_status,
            }
        )

    def delete(self, request, user_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        _hard_delete_user_data(site, user_id)
        return Response({"user_id": user_id, "site_id": site.effective_site_id})


class AdminSetTitleView(APIView):
    """PUT /api/v1/admin/title/<id>?site=<site_id>&url=<url> — refresh comment/page title."""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def put(self, request, comment_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        url = request.GET.get("url", "").strip()
        id_q = Q(external_id=comment_id)
        if comment_id.isdigit():
            id_q |= Q(id=int(comment_id))

        qs = PyRemark42Comment.objects.select_related("page").filter(id_q, page__site=site)
        if url:
            qs = qs.filter(Q(page__url=url) | Q(page__url=sanitize_url(url)))
        comment = qs.first()
        if not comment or not comment.page:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't set title",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        if not comment.is_deleted:
            try:
                title = fetch_page_title(comment.page.url, site.allowed_domains)
            except Exception as exc:
                return errors.error_response(
                    status.HTTP_500_INTERNAL_SERVER_ERROR,
                    str(exc),
                    "can't set title",
                    errors.ERR_INTERNAL,
                )
            comment.post_title = title[:500]
            comment.save(update_fields=["post_title"])
            comment.page.title = title[:500]
            comment.page.save(update_fields=["title"])

        return Response(
            {
                "id": comment_id,
                "locator": {"site": site.effective_site_id, "url": url or comment.page.url},
            }
        )

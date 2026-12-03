"""Remark42-compatible REST API views mounted at /api/v1/."""

from __future__ import annotations

import datetime
import re
import time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.mail import send_mail
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.drf_auth import get_remark42_user
from authentication.tokens import (
    JWT_COOKIE_NAME,
    Remark42User,
    encode_id,
    get_client_ip,
    is_plain_email,
    issue_auth_tokens,
    make_email_subscribe_token,
    parse_email_subscribe_token,
    set_auth_cookies,
)
from comments.api.serializers import build_comment_envelopes, serialize_comment
from comments.api.throttling import AdminRouteThrottle, OpenRouteThrottle, UpdateRouteThrottle
from comments.models import CommentVote, PyRemark42Comment, SiteUserStatus, UploadedImage
from comments.services import errors
from comments.services.formatting import (
    CommentValidationError,
    format_comment_text,
    sanitize_text,
    sanitize_url,
    validate_comment_text,
)
from comments.services.images import (
    cleanup_orphan_pictures,
    extract_picture_ids,
    rewrite_external_images_to_proxy,
)
from comments.services.restricted_words import matches_restricted_words
from comments.services.title import fetch_page_title
from comments.services.tree import (
    build_tree,
    compute_reachable_active_ids,
    filter_publicly_reachable_comments,
    filter_reachable_envelopes,
    limit_plain_comments,
    public_active_ids_by_page,
    sort_plain_comments,
)
from comments.services.voting import VoteError, cast_vote, hash_value
from pages.models import Page
from sites_app.models import CommentSite

User = get_user_model()
_DURATION_TOKEN_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")


def _get_site_admin_ids() -> set[str]:
    """Return Remark42 user IDs of Django staff/superusers."""
    ids: set[str] = set()
    for u in User.objects.filter(Q(is_staff=True) | Q(is_superuser=True), is_active=True):
        ids.add(f"admin_{u.pk}")
        if u.email:
            ids.add(f"email_{encode_id(u.email.lower())}")
    return ids


def _resolve_site(request, body_site: str = "") -> tuple[CommentSite | None, Response | None]:
    site_id = request.GET.get("site") or body_site or ""
    site = CommentSite.resolve(site_id)
    if not site:
        return None, errors.error_response(
            status.HTTP_400_BAD_REQUEST,
            f"site {site_id!r} not found",
            "can't find site",
            errors.ERR_SITE_NOT_FOUND,
        )
    return site, None


def _require_auth(
    request,
    site: CommentSite | None = None,
    *,
    reject_anon: bool = False,
    admin_only: bool = False,
) -> tuple[Remark42User | None, Response | None]:
    site_id = site.effective_site_id if site else request.GET.get("site", "")
    user = get_remark42_user(request, site_id=site_id)
    if user is None:
        return None, errors.error_response(
            status.HTTP_401_UNAUTHORIZED,
            "unauthorized",
            "authentication required",
            errors.ERR_NO_ACCESS,
        )
    if reject_anon and user.is_anon_provider:
        return None, errors.error_response(
            status.HTTP_403_FORBIDDEN,
            "anonymous user rejected",
            "access denied",
            errors.ERR_NO_ACCESS,
        )
    if admin_only and not user.admin:
        return None, errors.error_response(
            status.HTTP_403_FORBIDDEN,
            "admin only",
            "access denied",
            errors.ERR_NO_ACCESS,
        )
    if site is not None and not user.admin and user.site_id:
        if user.site_id not in (site.effective_site_id, site.api_key):
            return None, errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "site mismatch",
                "access denied",
                errors.ERR_NO_ACCESS,
            )
    return user, None


def _is_user_blocked(site: CommentSite, user_id: str) -> bool:
    st = SiteUserStatus.objects.filter(site=site, user_id=user_id, is_blocked=True).first()
    return bool(st and st.is_currently_blocked)


def _parse_since_ms(request) -> tuple[datetime.datetime | None, Response | None]:
    raw = request.GET.get("since", "").strip()
    if not raw:
        return None, None
    try:
        ms = int(raw)
        return datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc), None
    except (ValueError, OverflowError, OSError) as exc:
        return None, errors.error_response(
            status.HTTP_400_BAD_REQUEST,
            str(exc),
            "can't parse since",
            errors.ERR_DECODE,
        )


def _parse_go_duration(raw: str) -> datetime.timedelta | None:
    """Parse Go duration (e.g. '30m', '168h'). Empty/'undefined'/'0' means permanent."""
    if not raw or raw in ("undefined", "0", "+0"):
        return None
    if raw.startswith("-"):
        raise ValueError(f"negative ttl {raw!r}")
    pos = 0
    total_seconds = 0.0
    unit_mult = {
        "ns": 1e-9,
        "us": 1e-6,
        "µs": 1e-6,
        "ms": 1e-3,
        "s": 1.0,
        "m": 60.0,
        "h": 3600.0,
    }
    for m in _DURATION_TOKEN_RE.finditer(raw):
        if m.start() != pos:
            raise ValueError(f"invalid ttl {raw!r}")
        total_seconds += float(m.group(1)) * unit_mult[m.group(2)]
        pos = m.end()
    if pos != len(raw):
        raise ValueError(f"invalid ttl {raw!r}")
    if total_seconds == 0:
        return None
    return datetime.timedelta(seconds=total_seconds)


def _visible_comments_qs(site: CommentSite, page: Page | None, viewer: Remark42User | None):
    """Build base queryset of comments visible on a page or site."""
    qs = PyRemark42Comment.objects.select_related("page", "page__site", "user")
    if page is not None:
        qs = qs.filter(page=page)
    else:
        qs = qs.filter(page__site=site)

    # Include public comments (including public deleted tombstones for tree integrity).
    # Exclude unapproved (is_public=False) comments unless viewer is owner or admin.
    if viewer and viewer.admin:
        return qs
    if viewer:
        return qs.filter(Q(is_public=True) | Q(author_id=viewer.id))
    return qs.filter(is_public=True)


# =============================================================================
# Root utility endpoints
# =============================================================================


class PingView(APIView):
    """GET /ping — Remark42 health check."""

    permission_classes = [AllowAny]

    def get(self, request):
        return HttpResponse("pong", content_type="text/plain; charset=utf-8")


class RobotsTxtView(APIView):
    """GET /robots.txt — Remark42 robots policy."""

    permission_classes = [AllowAny]

    def get(self, request):
        allowed = [
            "/find",
            "/last",
            "/id",
            "/count",
            "/counts",
            "/list",
            "/config",
            "/user",
            "/img",
            "/avatar",
            "/picture",
        ]
        lines = ["User-agent: *", "Disallow: /auth/", "Disallow: /api/"]
        lines.extend(f"Allow: /api/v1{p}" for p in allowed)
        return HttpResponse("\n".join(lines) + "\n", content_type="text/plain; charset=utf-8")


# =============================================================================
# Public API endpoints
# =============================================================================


class ConfigView(APIView):
    """GET /api/v1/config?site=<site_id> — Remark42 site configuration."""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        admin_ids = sorted(_get_site_admin_ids())
        return Response(site.get_remark42_config(admin_ids=admin_ids))


class FindCommentsView(APIView):
    """GET /api/v1/find — list comments for a post (tree or plain format, sorted & paginated)."""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err

        url = request.GET.get("url", "").strip()
        sort_param = request.GET.get("sort", "-time")
        if sort_param.startswith(" "):
            # Query-string '+' decodes as space
            sort_param = "+" + sort_param[1:]

        view_mode = request.GET.get("view", "").lower()
        fmt = request.GET.get("format", "plain").lower()
        offset_id = request.GET.get("offset_id", "").strip()

        limit_raw = request.GET.get("limit", "").strip()
        limit = 0
        if limit_raw:
            try:
                limit = int(limit_raw)
            except ValueError as exc:
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    str(exc),
                    "bad limit value",
                    errors.ERR_COMMENT_NOT_FOUND,
                )

        since_dt, since_err = _parse_since_ms(request)
        if since_err:
            return since_err
        if fmt == "tree":
            since_dt = None

        viewer = get_remark42_user(request, site_id=site.effective_site_id)
        admin_ids = _get_site_admin_ids()

        page = None
        if url:
            page = Page.get_for_url(site, url) or Page.get_for_url(site, sanitize_url(url))

        if url and page is None:
            info = {"url": url, "count": 0, "count_left": 0}
            return Response({"comments": [], "info": info})

        qs = _visible_comments_qs(site, page, viewer)
        if not url:
            # Site-wide queries exclude deleted comments
            qs = qs.filter(is_deleted=False, is_removed=False)
        if since_dt is not None:
            qs = qs.filter(submit_date__gt=since_dt)

        comments_list = list(qs)
        if page is None and not (viewer and viewer.admin):
            comments_list = filter_publicly_reachable_comments(comments_list)

        if page is not None:
            if since_dt is None:
                # comments_list is a superset of all is_public=True comments on this page
                _, public_active_ids = compute_reachable_active_ids(
                    (
                        c.id,
                        c.parent_id,
                        bool(c.is_public),
                        bool(c.is_public and not c.is_deleted and not c.is_removed),
                    )
                    for c in comments_list
                )
            else:
                public_active_ids = public_active_ids_by_page([page.id]).get(page.id, set())
                if not (viewer and viewer.admin):
                    comments_list = [
                        c
                        for c in comments_list
                        if c.id in public_active_ids
                        or (viewer and c.author_id == viewer.id)
                        or (c.is_public and (c.is_deleted or c.is_removed))
                    ]
        else:
            public_active_ids = set()

        envelopes = build_comment_envelopes(
            comments_list, site=site, viewer=viewer, admin_ids=admin_ids
        )
        if page is not None and since_dt is None:
            envelopes = filter_reachable_envelopes(envelopes)

        if view_mode == "user":
            envelopes = [
                {
                    **env,
                    "data": {"id": env["data"]["id"], "user": env["data"]["user"]},
                }
                for env in envelopes
                if not env["_deleted"]
            ]

        if page is not None:
            post_info = page.to_post_info()
            if since_dt is not None:
                post_info["count"] = sum(1 for c in comments_list if c.id in public_active_ids)
            else:
                post_info["count"] = len(public_active_ids)
        else:
            non_deleted = [e for e in envelopes if not e["_deleted"]]
            post_info = {
                "count": len(non_deleted),
                "count_left": 0,
            }

        if fmt == "tree":
            nodes, count_left, last_comment, pinned = build_tree(
                envelopes, sort_type=sort_param, limit=limit, offset_id=offset_id
            )
            post_info["count_left"] = count_left
            if last_comment:
                post_info["last_comment"] = last_comment
            payload: dict = {"comments": nodes, "info": post_info}
            if pinned:
                payload["pinned"] = pinned
            return Response(payload)

        # Plain format
        sorted_envs = sort_plain_comments(envelopes, sort_param)
        if limit > 0 or offset_id:
            sorted_envs, count_left, last_comment = limit_plain_comments(
                sorted_envs, limit=limit, offset_id=offset_id
            )
            post_info["count_left"] = count_left
            if last_comment:
                post_info["last_comment"] = last_comment

        return Response(
            {
                "comments": [e["data"] for e in sorted_envs],
                "info": post_info,
            }
        )


def _find_comment(
    site: CommentSite, comment_id: str | int, url: str = ""
) -> PyRemark42Comment | None:
    """Resolve a comment by integer primary key OR imported external_id on `site`."""
    cid_str = str(comment_id).strip()
    id_q = Q(external_id=cid_str)
    if cid_str.isdigit():
        id_q |= Q(id=int(cid_str))
    qs = PyRemark42Comment.objects.select_related("page", "page__site", "user").filter(
        id_q, page__site=site
    )
    if url:
        qs = qs.filter(Q(page__url=url) | Q(page__url=sanitize_url(url)))
    return qs.first()


class CommentByIDView(APIView):
    """GET /api/v1/id/<id>?site=<site_id>&url=<url> — get a single comment."""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request, comment_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        url = request.GET.get("url", "").strip()

        comment = _find_comment(site, comment_id, url=url)
        if not comment:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't get comment by id",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        viewer = get_remark42_user(request, site_id=site.effective_site_id)
        user_votes = {}
        if viewer:
            v = CommentVote.objects.filter(comment=comment, voter_id=viewer.id).first()
            if v:
                user_votes[comment.id] = v.vote
        statuses = {
            st.user_id: st
            for st in SiteUserStatus.objects.filter(site=site, user_id=comment.effective_author_id)
        }
        return Response(
            serialize_comment(
                comment,
                viewer=viewer,
                user_votes=user_votes,
                user_statuses=statuses,
                admin_ids=_get_site_admin_ids(),
            )
        )


class UserCommentsView(APIView):
    """GET /api/v1/comments?site=<site_id>&user=<user_id>&limit=<n>&skip=<n>"""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err

        user_id = request.GET.get("user", "").strip()
        if not user_id:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "user parameter required",
                "can't get comment by user id",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        try:
            limit = int(request.GET.get("limit", "0") or 0)
        except ValueError:
            limit = 0
        try:
            skip = int(request.GET.get("skip", "0") or 0)
        except ValueError:
            skip = 0

        qs = (
            PyRemark42Comment.objects.select_related("page", "page__site", "user")
            .filter(
                page__site=site,
                author_id=user_id,
                is_public=True,
                is_deleted=False,
                is_removed=False,
            )
            .order_by("-submit_date")
        )
        reachable_comments = filter_publicly_reachable_comments(list(qs))
        total = len(reachable_comments)
        if skip > 0:
            reachable_comments = reachable_comments[skip:]
        if limit > 0:
            reachable_comments = reachable_comments[:limit]

        viewer = get_remark42_user(request, site_id=site.effective_site_id)
        envelopes = build_comment_envelopes(
            reachable_comments, site=site, viewer=viewer, admin_ids=_get_site_admin_ids()
        )
        return Response({"comments": [e["data"] for e in envelopes], "count": total})


class LastCommentsView(APIView):
    """GET /api/v1/last/<limit>?site=<site_id>&since=<ms>"""

    permission_classes = [AllowAny]

    def get(self, request, limit: int):
        site, err = _resolve_site(request)
        if err:
            return err

        since_dt, since_err = _parse_since_ms(request)
        if since_err:
            return since_err

        qs = (
            PyRemark42Comment.objects.select_related("page", "page__site", "user")
            .filter(page__site=site, is_public=True, is_deleted=False, is_removed=False)
            .order_by("-submit_date")
        )
        if since_dt is not None:
            qs = qs.filter(submit_date__gt=since_dt)
        reachable_comments = filter_publicly_reachable_comments(list(qs))
        if limit > 0:
            reachable_comments = reachable_comments[: min(limit, 1000)]

        viewer = get_remark42_user(request, site_id=site.effective_site_id)
        envelopes = build_comment_envelopes(
            reachable_comments, site=site, viewer=viewer, admin_ids=_get_site_admin_ids()
        )
        return Response([e["data"] for e in envelopes])


class CountView(APIView):
    """GET /api/v1/count?site=<site_id>&url=<url>"""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        url = request.GET.get("url", "").strip()
        page = Page.get_for_url(site, url) or Page.get_for_url(site, sanitize_url(url))
        count = len(public_active_ids_by_page([page.id]).get(page.id, ())) if page else 0
        return Response({"count": count, "locator": {"site": site.effective_site_id, "url": url}})


class CountsView(APIView):
    """POST /api/v1/counts?site=<site_id> — batch comment counts for list of URLs."""

    permission_classes = [AllowAny]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        urls = request.data
        if not isinstance(urls, list):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "expected list of post urls",
                "can't get list of posts from request",
                errors.ERR_DECODE,
            )

        resolved_pages: list[tuple[str, Page | None]] = []
        for url in urls:
            if not isinstance(url, str):
                continue
            page = Page.get_for_url(site, url) or Page.get_for_url(site, sanitize_url(url))
            resolved_pages.append((url, page))

        active_by_page = public_active_ids_by_page(p.id for _, p in resolved_pages if p is not None)
        results = [
            {
                "url": url,
                "count": len(active_by_page.get(page.id, ())) if page is not None else 0,
            }
            for url, page in resolved_pages
        ]
        return Response(results)


class ListPostsView(APIView):
    """GET /api/v1/list?site=<site_id>&limit=<n>&skip=<n>"""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        try:
            limit = int(request.GET.get("limit", "0") or 0)
        except ValueError:
            limit = 0
        try:
            skip = int(request.GET.get("skip", "0") or 0)
        except ValueError:
            skip = 0

        qs = Page.objects.filter(site=site).order_by("-last_comment_at", "-created_at")
        if skip > 0:
            qs = qs[skip:]
        if limit > 0:
            qs = qs[:limit]
        pages = list(qs)
        active_by_page = public_active_ids_by_page(p.id for p in pages)
        payload = []
        for p in pages:
            info = p.to_post_info()
            info["count"] = len(active_by_page.get(p.id, ()))
            payload.append(info)
        return Response(payload)


class PostInfoView(APIView):
    """GET /api/v1/info?site=<site_id>&url=<url>"""

    permission_classes = [AllowAny]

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
                "can't get post info",
                errors.ERR_POST_NOT_FOUND,
            )
        info = page.to_post_info()
        info["count"] = len(public_active_ids_by_page([page.id]).get(page.id, ()))
        return Response(info)


# =============================================================================
# Protected API endpoints
# =============================================================================


class UserInfoView(APIView):
    """GET /api/v1/user?site=<site_id> — returns authenticated Remark42 User."""

    permission_classes = [AllowAny]

    def get(self, request):
        site_param = request.GET.get("site", "")
        site = CommentSite.resolve(site_param) if site_param else None
        user, err = _require_auth(request, site=site)
        if err:
            return err

        verified = False
        blocked = False
        email_sub = False
        if site is not None:
            st = SiteUserStatus.objects.filter(site=site, user_id=user.id).first()
            if st:
                verified = st.is_verified
                blocked = st.is_currently_blocked
                email_sub = bool(st.email_subscription)

        resp = Response(
            user.to_dict(
                verified=verified,
                blocked=blocked,
                email_subscription=email_sub,
            )
        )
        # Bridge Django session logins (e.g. /admin/) into Remark42 JWT + XSRF cookies
        # so both the built-in widget and Remark42's frontend authenticate seamlessly.
        if not isinstance(request.user, Remark42User) and JWT_COOKIE_NAME not in request.COOKIES:
            jwt_token, xsrf_token = issue_auth_tokens(user)
            set_auth_cookies(resp, jwt_token, xsrf_token, request=request)
        return resp


class PreviewCommentView(APIView):
    """POST /api/v1/preview — render Markdown preview HTML."""

    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        site, err = _resolve_site(request, body_site=body.get("site", ""))
        if err:
            return err

        user, auth_err = _require_auth(request, site=site)
        if auth_err:
            return auth_err

        raw_text = body.get("text", "")
        if not isinstance(raw_text, str):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid text field",
                "can't bind comment",
                errors.ERR_DECODE,
            )

        try:
            validate_comment_text(
                raw_text,
                min_size=site.min_comment_size,
                max_size=site.max_comment_size,
            )
        except CommentValidationError as exc:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                str(exc),
                "invalid comment",
                errors.ERR_COMMENT_VALIDATION,
            )

        rendered = format_comment_text(raw_text, disable_fancy=site.disable_fancy_text_formatting)

        # Verify referenced uploaded pictures exist (Remark42 ErrImgNotFound = 20)
        for pic_id in extract_picture_ids(rendered):
            user_hash, image_id = pic_id.split("/", 1)
            if not UploadedImage.objects.filter(user_hash=user_hash, image_id=image_id).exists():
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "image not found",
                    "can't load picture from the comment",
                    errors.ERR_IMG_NOT_FOUND,
                )

        if getattr(settings, "PYREMARK42_EXTERNAL_IMAGE_PROXY", False):
            base_url = (
                getattr(settings, "PYREMARK42_URL", "").rstrip("/")
                or f"{request.scheme}://{request.get_host()}"
            )
            rendered = rewrite_external_images_to_proxy(
                rendered, base_url, expires=int(time.time()) + 30 * 60
            )

        return HttpResponse(
            rendered, status=status.HTTP_200_OK, content_type="text/html; charset=utf-8"
        )


class CreateCommentView(APIView):
    """POST /api/v1/comment — create a new Remark42 comment."""

    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        locator = body.get("locator") or {}
        if not isinstance(locator, dict):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid locator",
                "can't bind comment",
                errors.ERR_DECODE,
            )

        site, err = _resolve_site(request, body_site=locator.get("site") or body.get("site", ""))
        if err:
            return err

        user, auth_err = _require_auth(request, site=site)
        if auth_err:
            return auth_err

        # Validate & sanitize post URL
        raw_url = locator.get("url", "")
        clean_url = sanitize_url(raw_url)
        if not clean_url:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"invalid post url {raw_url!r}",
                "invalid comment",
                errors.ERR_COMMENT_VALIDATION,
            )

        # Validate comment text
        orig_text = body.get("text", "")
        if not isinstance(orig_text, str):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid text",
                "can't bind comment",
                errors.ERR_DECODE,
            )
        try:
            validate_comment_text(
                orig_text,
                min_size=site.min_comment_size,
                max_size=site.max_comment_size,
            )
        except CommentValidationError as exc:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                str(exc),
                "invalid comment",
                errors.ERR_COMMENT_VALIDATION,
            )

        # Check user blocked
        if _is_user_blocked(site, user.id):
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "user blocked",
                errors.ERR_USER_BLOCKED,
            )

        # Render Markdown & sanitize HTML
        rendered_html = format_comment_text(
            orig_text, disable_fancy=site.disable_fancy_text_formatting
        )
        if getattr(settings, "PYREMARK42_EXTERNAL_IMAGE_PROXY", False):
            base_url = (
                getattr(settings, "PYREMARK42_URL", "").rstrip("/")
                or f"{request.scheme}://{request.get_host()}"
            )
            rendered_html = rewrite_external_images_to_proxy(rendered_html, base_url)

        # Check restricted words on rendered HTML (matching Remark42)
        if matches_restricted_words(site.restricted_words, rendered_html):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "comment contains restricted words",
                "invalid comment",
                errors.ERR_COMMENT_RESTRICT_WORDS,
            )

        # Check/create page and read-only status
        raw_title = sanitize_text(body.get("title", "") or "")
        existing_page = Page.get_for_url(site, clean_url) or Page.get_for_url(site, raw_url)
        if (
            not raw_title
            and (existing_page is None or not existing_page.title)
            and getattr(settings, "PYREMARK42_AUTO_FETCH_TITLE", False)
        ):
            try:
                raw_title = sanitize_text(fetch_page_title(clean_url, site.allowed_domains))
            except Exception:
                raw_title = ""

        if existing_page is not None:
            page = existing_page
            if raw_title and not page.title:
                page.title = raw_title
                page.save(update_fields=["title"])
        else:
            page = Page.get_or_create_for_url(site, clean_url, title=raw_title)

        if page.is_read_only:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "old post, read-only",
                errors.ERR_READ_ONLY,
            )

        if user.is_anon_provider and not page.allows_anonymous:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "anonymous comments are not allowed",
                "access denied",
                errors.ERR_NO_ACCESS,
            )

        # Validate parent reply if pid is given (supports integer PK or imported external_id)
        parent = None
        pid_raw = body.get("pid", "")
        if pid_raw not in ("", None, 0, "0"):
            pid_str = str(pid_raw).strip()
            pid_q = Q(external_id=pid_str)
            if pid_str.isdigit():
                pid_q |= Q(id=int(pid_str))
            parent = PyRemark42Comment.objects.filter(pid_q, page=page).first()
            if not parent:
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "parent comment not found",
                    "can't find parent comment",
                    errors.ERR_COMMENT_NOT_FOUND,
                )

            # Walk parent chain to verify actual nesting depth and catch broken orphan chains
            depth = 1
            cur = parent
            visited = {cur.id}
            while cur.remark_parent_id:
                if depth >= site.max_thread_level:
                    return errors.error_response(
                        status.HTTP_400_BAD_REQUEST,
                        f"a reply can be at most {site.max_thread_level} replies "
                        "below a top-level comment",
                        "invalid comment",
                        errors.ERR_COMMENT_VALIDATION,
                    )
                anc = PyRemark42Comment.objects.filter(id=cur.parent_id, page=page).first()
                if anc is None or anc.id in visited:
                    return errors.error_response(
                        status.HTTP_500_INTERNAL_SERVER_ERROR,
                        "can't read the thread",
                        "can't check reply depth",
                        errors.ERR_INTERNAL,
                    )
                visited.add(anc.id)
                cur = anc
                depth += 1
            if depth > site.max_thread_level:
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    f"a reply can be at most {site.max_thread_level} replies "
                    "below a top-level comment",
                    "invalid comment",
                    errors.ERR_COMMENT_VALIDATION,
                )

        # Moderation status
        if user.admin:
            is_public = True
        elif user.is_anon_provider:
            is_public = not site.moderation_enabled
        else:
            is_public = not site.moderation_enabled or site.auto_approve_authenticated

        client_ip = get_client_ip(request)
        ip_hashed = hash_value(client_ip) if client_ip else ""

        comment = PyRemark42Comment(
            page=page,
            comment=rendered_html,
            orig=orig_text,
            post_title=raw_title or page.title,
            parent_id=parent.id if parent else 0,
            level=parent.level + 1 if parent else 0,
            user=user.django_user if not user.is_anon_provider else None,
            author_id=user.id,
            author_picture=sanitize_url(user.picture) if user.picture else "",
            user_name=sanitize_text(user.name),
            user_email=user.email,
            anonymous_name=sanitize_text(user.name) if user.is_anon_provider else "",
            ip_address=client_ip or None,
            ip_hash=ip_hashed,
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:500],
            is_public=is_public,
            content_type=ContentType.objects.get_for_model(Page),
            object_pk=str(page.pk),
            site_id=1,
        )
        comment.save()

        # Fire django-comments signal for reply notifications
        from django_comments.signals import comment_was_posted

        comment_was_posted.send(sender=comment.__class__, comment=comment, request=request)

        if is_public:
            page.update_comment_count()

        statuses = {
            st.user_id: st for st in SiteUserStatus.objects.filter(site=site, user_id=user.id)
        }
        return Response(
            serialize_comment(
                comment,
                viewer=user,
                user_votes={},
                user_statuses=statuses,
                admin_ids=_get_site_admin_ids(),
            ),
            status=status.HTTP_201_CREATED,
        )


class UpdateCommentView(APIView):
    """PUT /api/v1/comment/<id>?site=<site_id>&url=<url> — edit or delete own comment."""

    permission_classes = [AllowAny]
    throttle_classes = [UpdateRouteThrottle]

    def put(self, request, comment_id: str):
        body = request.data if isinstance(request.data, dict) else {}
        site, err = _resolve_site(request, body_site=body.get("site", ""))
        if err:
            return err

        user, auth_err = _require_auth(request, site=site)
        if auth_err:
            return auth_err

        url = request.GET.get("url", "").strip()
        comment = _find_comment(site, comment_id, url=url)
        if not comment:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't find comment",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        # Ownership check (matching Remark42: PUT /comment/{id} is for own comments)
        if comment.effective_author_id != user.id:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "can not edit comments for other users",
                errors.ERR_NO_ACCESS,
            )

        is_delete = bool(body.get("delete", False))

        # Blocked check (deleting own comment stays allowed)
        if not is_delete and _is_user_blocked(site, user.id):
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "user blocked",
                errors.ERR_USER_BLOCKED,
            )

        # Read-only check (admin edit and self-delete stay allowed)
        if not is_delete and not user.admin and comment.page and comment.page.is_read_only:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "old post, read-only",
                errors.ERR_READ_ONLY,
            )

        # Edit window & reply check (bypassed only for admins when site.admin_edit is True)
        if not (user.admin and site.admin_edit):
            if not comment.within_edit_window(site.edit_duration):
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    f"too late to edit {comment.id}",
                    "can't update comment",
                    errors.ERR_COMMENT_EDIT_EXPIRED,
                )
            if comment.has_active_replies():
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    f"parent comment with reply can't be edited, {comment.id}",
                    "can't update comment",
                    errors.ERR_COMMENT_EDIT_CHANGED,
                )

        if comment.is_deleted and not is_delete:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"deleted comment can't be edited, {comment.id}",
                "can't update comment",
                errors.ERR_COMMENT_REJECTED,
            )

        old_pics = set(extract_picture_ids(comment.comment))

        if is_delete:
            comment.soft_delete(user=user.django_user if not user.is_anon_provider else None)
            if comment.page:
                comment.page.update_comment_count()
            cleanup_orphan_pictures(site, comment.effective_author_id, old_pics)
        else:
            new_orig = body.get("text", "")
            if not isinstance(new_orig, str):
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "invalid text",
                    "can't read comment details from body",
                    errors.ERR_DECODE,
                )
            try:
                validate_comment_text(
                    new_orig,
                    min_size=site.min_comment_size,
                    max_size=site.max_comment_size,
                )
            except CommentValidationError as exc:
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    str(exc),
                    "invalid comment",
                    errors.ERR_COMMENT_VALIDATION,
                )

            rendered_html = format_comment_text(
                new_orig, disable_fancy=site.disable_fancy_text_formatting
            )
            if getattr(settings, "PYREMARK42_EXTERNAL_IMAGE_PROXY", False):
                base_url = (
                    getattr(settings, "PYREMARK42_URL", "").rstrip("/")
                    or f"{request.scheme}://{request.get_host()}"
                )
                rendered_html = rewrite_external_images_to_proxy(rendered_html, base_url)

            if matches_restricted_words(site.restricted_words, rendered_html):
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "comment contains restricted words",
                    "invalid comment",
                    errors.ERR_COMMENT_RESTRICT_WORDS,
                )

            comment.orig = new_orig
            comment.comment = rendered_html
            comment.edit_count += 1
            comment.last_edited_at = timezone.now()
            comment.edit_summary = sanitize_text(body.get("summary", "") or "")
            comment.save(
                update_fields=[
                    "orig",
                    "comment",
                    "edit_count",
                    "last_edited_at",
                    "edit_summary",
                ]
            )
            removed_pics = old_pics - set(extract_picture_ids(rendered_html))
            if removed_pics:
                cleanup_orphan_pictures(site, comment.effective_author_id, removed_pics)

        statuses = {
            st.user_id: st
            for st in SiteUserStatus.objects.filter(site=site, user_id=comment.effective_author_id)
        }
        return Response(
            serialize_comment(
                comment,
                viewer=user,
                user_votes={},
                user_statuses=statuses,
                admin_ids=_get_site_admin_ids(),
            )
        )


class VoteView(APIView):
    """PUT /api/v1/vote/<id>?site=<site_id>&url=<url>&vote=1 — upvote/downvote a comment."""

    permission_classes = [AllowAny]
    throttle_classes = [UpdateRouteThrottle]

    def put(self, request, comment_id: str):
        site, err = _resolve_site(request)
        if err:
            return err

        user, auth_err = _require_auth(request, site=site, reject_anon=not site.anon_vote)
        if auth_err:
            return auth_err

        if _is_user_blocked(site, user.id):
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "user blocked",
                errors.ERR_USER_BLOCKED,
            )

        url = request.GET.get("url", "").strip()
        comment = _find_comment(site, comment_id, url=url)
        if not comment:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't vote for comment",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        if comment.page and comment.page.is_read_only:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "old post, read-only",
                errors.ERR_READ_ONLY,
            )

        vote_up = request.GET.get("vote") == "1"
        try:
            updated = cast_vote(
                comment,
                voter_id=user.id,
                vote_up=vote_up,
                voter_ip=get_client_ip(request),
            )
        except VoteError as exc:
            return errors.error_response(
                exc.http_status,
                str(exc),
                "can't vote for comment",
                exc.code,
            )

        return Response({"id": str(updated.id), "score": updated.score})


# =============================================================================
# User email subscription endpoints (used by Remark42 frontend comment form)
# =============================================================================


class EmailSubscriptionView(APIView):
    """GET/DELETE /api/v1/email?site=<site_id>"""

    permission_classes = [AllowAny]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err
        st = SiteUserStatus.objects.filter(site=site, user_id=user.id).first()
        address = st.email_subscription if st else ""
        return Response({"user": user.to_dict(), "address": address})

    def delete(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err
        SiteUserStatus.objects.filter(site=site, user_id=user.id).update(email_subscription="")
        return Response({"deleted": True})


class EmailSubscribeView(APIView):
    """POST /api/v1/email/subscribe — request or auto-confirm email reply subscription."""

    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        site, err = _resolve_site(request, body_site=body.get("site", ""))
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err

        address = (body.get("address") or request.GET.get("address") or "").strip().lower()
        if not is_plain_email(address):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "not an email address",
                "address parameter has to be an email address",
                errors.ERR_INTERNAL,
            )

        st, _ = SiteUserStatus.objects.get_or_create(
            site=site, user_id=user.id, defaults={"user_name": user.name}
        )
        if st.email_subscription == address:
            return errors.error_response(
                status.HTTP_409_CONFLICT,
                "already verified",
                "email address is already verified for this user",
                errors.ERR_INTERNAL,
            )

        # Auto-confirm if user logged in with the same email address
        if user.id == f"email_{encode_id(address)}":
            st.email_subscription = address
            st.save(update_fields=["email_subscription"])
            return Response(
                {"user": user.to_dict(email_subscription=True), "address": address, "updated": True}
            )

        tkn = make_email_subscribe_token(user.id, address, site.effective_site_id)
        base_url = getattr(settings, "PYREMARK42_URL", "").rstrip("/") or (
            f"{request.scheme}://{request.get_host()}"
        )
        confirm_url = f"{base_url}/email/subscribe.html?tkn={tkn}"
        send_mail(
            subject=f"Confirm email subscription on {site.name}",
            message=(
                f"Confirm your email subscription by opening:\n{confirm_url}\n\n"
                f"Or paste this confirmation token:\n\n{tkn}\n"
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[address],
            fail_silently=True,
        )
        return Response({"user": user.to_dict(), "address": address, "updated": False})


class EmailConfirmView(APIView):
    """POST /api/v1/email/confirm — confirm email subscription token."""

    permission_classes = [AllowAny]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        site, err = _resolve_site(request, body_site=body.get("site", ""))
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err

        tkn = (body.get("token") or request.GET.get("tkn") or "").strip()
        claims = parse_email_subscribe_token(tkn)
        if (
            not claims
            or claims.get("user_id") != user.id
            or claims.get("site") != site.effective_site_id
        ):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid confirmation token",
                "invalid handshake token",
                errors.ERR_INTERNAL,
            )

        address = claims["email"]
        SiteUserStatus.objects.update_or_create(
            site=site,
            user_id=user.id,
            defaults={"user_name": user.name, "email_subscription": address},
        )
        return Response(
            {"user": user.to_dict(email_subscription=True), "address": address, "updated": True}
        )


# =============================================================================
# Admin API endpoints
# =============================================================================


class AdminDeleteCommentView(APIView):
    """DELETE /api/v1/admin/comment/<id>?site=<site_id>&url=<url>"""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def delete(self, request, comment_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        url = request.GET.get("url", "").strip()
        comment = _find_comment(site, comment_id, url=url)
        if not comment:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't delete comment",
                errors.ERR_COMMENT_NOT_FOUND,
            )

        old_pics = set(extract_picture_ids(comment.comment))
        author_id = comment.effective_author_id
        comment.soft_delete(user=user.django_user)
        if comment.page:
            comment.page.update_comment_count()
        cleanup_orphan_pictures(site, author_id, old_pics)

        return Response(
            {"id": str(comment_id), "locator": {"site": site.effective_site_id, "url": url}}
        )


class AdminPinCommentView(APIView):
    """PUT /api/v1/admin/pin/<id>?site=<site_id>&url=<url>&pin=1"""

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
        pin_status = request.GET.get("pin") == "1"
        comment = _find_comment(site, comment_id, url=url)
        if not comment:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"comment {comment_id} not found",
                "can't set pin status",
                errors.ERR_ACTION_REJECTED,
            )

        comment.is_pinned = pin_status
        comment.save(update_fields=["is_pinned"])
        return Response(
            {
                "id": str(comment_id),
                "locator": {"site": site.effective_site_id, "url": url},
                "pin": pin_status,
            }
        )


class AdminReadOnlyView(APIView):
    """PUT /api/v1/admin/readonly?site=<site_id>&url=<url>&ro=1"""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def put(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        url = request.GET.get("url", "").strip()
        ro_status = request.GET.get("ro") == "1"
        clean_url = sanitize_url(url) or url
        page = Page.get_for_url(site, url) or Page.get_for_url(site, clean_url)
        if not page:
            if not clean_url:
                return errors.error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "post url required",
                    "can't set readonly status",
                    errors.ERR_POST_NOT_FOUND,
                )
            page = Page.get_or_create_for_url(site, clean_url)

        if not ro_status and page.is_read_only_by_age:
            return errors.error_response(
                status.HTTP_403_FORBIDDEN,
                "rejected",
                "read-only due the age",
                errors.ERR_ACTION_REJECTED,
            )

        page.read_only = ro_status
        page.comments_enabled = not ro_status
        page.save(update_fields=["read_only", "comments_enabled"])
        return Response(
            {
                "locator": {"site": site.effective_site_id, "url": url},
                "read-only": ro_status,
            }
        )


class AdminVerifyUserView(APIView):
    """PUT /api/v1/admin/verify/<user_id>?site=<site_id>&verified=1"""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def put(self, request, user_id: str):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        verified = request.GET.get("verified") == "1"
        SiteUserStatus.objects.update_or_create(
            site=site, user_id=user_id, defaults={"is_verified": verified}
        )
        return Response({"user": user_id, "verified": verified})


class AdminBlockedUsersView(APIView):
    """GET /api/v1/admin/blocked?site=<site_id>"""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        blocked = []
        for st in SiteUserStatus.objects.filter(site=site, is_blocked=True):
            if st.is_currently_blocked:
                blocked.append(
                    {
                        "id": st.user_id,
                        "name": st.user_name,
                        "time": (
                            st.blocked_until.isoformat().replace("+00:00", "Z")
                            if st.blocked_until
                            else "9999-12-31T23:59:59Z"
                        ),
                    }
                )
        return Response(blocked)

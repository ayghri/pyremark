"""Admin export, import, remap, and wait endpoints matching Remark42 migrator."""

from __future__ import annotations

from django.core.cache import cache
from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import BaseParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from comments.api.throttling import AdminRouteThrottle
from comments.api.views import _require_auth, _resolve_site
from comments.services import errors
from comments.services.migrator import (
    MigratorError,
    export_native_bytes,
    export_native_lines,
    import_by_provider,
    remap_site_urls,
)

_BUSY_KEY_PREFIX = "pyremark42:migrator_busy:"


class _RawBytesParser(BaseParser):
    """Accept raw NDJSON/XML/gzip/text request bodies for /admin/import & /admin/remap."""

    media_type = "*/*"

    def parse(self, stream, media_type=None, parser_context=None):
        return stream.read()


class AdminExportView(APIView):
    """GET /api/v1/admin/export?site=<site_id>&mode=file|stream"""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        mode = request.GET.get("mode", "stream").lower()
        if mode == "file":
            gz_bytes = export_native_bytes(site, compress=True)
            today = timezone.now().strftime("%Y%m%d")
            filename = f"{site.effective_site_id}-{today}.json.gz"
            resp = HttpResponse(gz_bytes, content_type="application/gzip")
            resp["Content-Disposition"] = f"attachment;filename={filename}"
            resp["Content-Length"] = str(len(gz_bytes))
            return resp

        return StreamingHttpResponse(
            export_native_lines(site),
            content_type="application/x-ndjson; charset=utf-8",
        )


def _run_import(site, provider: str, raw_bytes: bytes) -> Response:
    busy_key = f"{_BUSY_KEY_PREFIX}{site.effective_site_id}"
    if not cache.add(busy_key, True, timeout=300):
        return errors.error_response(
            status.HTTP_409_CONFLICT,
            "already running",
            "import rejected",
            errors.ERR_ACTION_REJECTED,
        )
    try:
        count = import_by_provider(site, provider, raw_bytes)
    except MigratorError as exc:
        return errors.error_response(
            status.HTTP_400_BAD_REQUEST,
            str(exc),
            "import rejected",
            errors.ERR_ACTION_REJECTED,
        )
    finally:
        cache.delete(busy_key)

    return Response(
        {"status": "import request accepted", "count": count},
        status=status.HTTP_202_ACCEPTED,
    )


class AdminImportView(APIView):
    """POST /api/v1/admin/import?site=<site_id>&provider=native|disqus|wordpress|commento"""

    permission_classes = [AllowAny]
    parser_classes = [_RawBytesParser]
    throttle_classes = [AdminRouteThrottle]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        provider = request.GET.get("provider", "native")
        raw = request.data if isinstance(request.data, bytes) else request.body
        return _run_import(site, provider, raw)


class AdminImportFormView(APIView):
    """POST /api/v1/admin/import/form?site=<site_id>&provider=... — multipart 'file' upload."""

    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser]
    throttle_classes = [AdminRouteThrottle]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        uploaded = request.FILES.get("file")
        if not uploaded:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "file field missing",
                "can't get import file from the request",
                errors.ERR_INTERNAL,
            )

        provider = request.GET.get("provider", "native")
        return _run_import(site, provider, uploaded.read())


class AdminRemapView(APIView):
    """POST /api/v1/admin/remap?site=<site_id> — remap post URLs from text rules."""

    permission_classes = [AllowAny]
    parser_classes = [_RawBytesParser]
    throttle_classes = [AdminRouteThrottle]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        raw = request.data if isinstance(request.data, bytes) else request.body
        rules_text = raw.decode("utf-8", errors="replace")
        try:
            count = remap_site_urls(site, rules_text)
        except MigratorError as exc:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                str(exc),
                "remap failed, bad given rules",
                errors.ERR_DECODE,
            )

        return Response(
            {"status": "convert request accepted", "remapped": count},
            status=status.HTTP_202_ACCEPTED,
        )


class AdminWaitView(APIView):
    """GET /api/v1/admin/wait?site=<site_id> — report migration completion status."""

    permission_classes = [AllowAny]
    throttle_classes = [AdminRouteThrottle]

    def get(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        _, auth_err = _require_auth(request, site=site, admin_only=True)
        if auth_err:
            return auth_err

        return Response({"status": "completed", "site_id": site.effective_site_id})

"""Image upload, serving, signed external image proxy, and avatar views."""

from __future__ import annotations

import uuid

from django.core.files.base import ContentFile
from django.http import HttpResponse
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from authentication.tokens import encode_id
from comments.api.throttling import OpenRouteThrottle, UpdateRouteThrottle
from comments.api.views import _require_auth, _resolve_site
from comments.models import UploadedImage
from comments.services import errors
from comments.services.images import (
    etag_matches,
    ext_for_mime,
    fetch_proxied_image,
    generate_identicon_svg,
    is_safe_id_segment,
    safe_img_content_type,
    set_image_defense_headers,
    verify_proxy_params,
)


def _picture_error(http_status: int, err_msg: str, details: str, code: int) -> Response:
    resp = errors.error_response(http_status, err_msg, details, code)
    resp["Cache-Control"] = "no-store"
    set_image_defense_headers(resp)
    return resp


class PictureUploadView(APIView):
    """POST /api/v1/picture?site=<site_id> — upload an image from multipart 'file'."""

    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser]
    throttle_classes = [UpdateRouteThrottle]

    def post(self, request):
        site, err = _resolve_site(request)
        if err:
            return err
        user, auth_err = _require_auth(request, site=site, reject_anon=True)
        if auth_err:
            return auth_err

        if site.max_image_size <= 0:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "image uploads are disabled",
                "can't save image",
                errors.ERR_ACTION_REJECTED,
            )

        uploaded = request.FILES.get("file")
        if not uploaded:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "file field missing",
                "can't get image file from the request",
                errors.ERR_INTERNAL,
            )

        if uploaded.size > site.max_image_size:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"can't load image: file is too large (limit {site.max_image_size} bytes)",
                "can't save image",
                errors.ERR_INTERNAL,
            )

        data = uploaded.read(site.max_image_size + 1)
        if len(data) > site.max_image_size:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                f"can't load image: file is too large (limit {site.max_image_size} bytes)",
                "can't save image",
                errors.ERR_INTERNAL,
            )

        mime = safe_img_content_type(data)
        if not mime:
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "can't load image: file format not allowed",
                "can't save image",
                errors.ERR_INTERNAL,
            )

        user_hash = encode_id(user.id)[:16]
        image_id = uuid.uuid4().hex
        ext = ext_for_mime(mime)

        img = UploadedImage(
            site=site,
            user_id=user.id,
            user_hash=user_hash,
            image_id=image_id,
            content_type=mime,
            size=len(data),
        )
        img.file.save(f"{user_hash}_{image_id}.{ext}", ContentFile(data), save=True)
        return Response({"id": img.picture_key})


class PictureServeView(APIView):
    """GET /api/v1/picture/<user_hash>/<image_id> — serve an uploaded comment image."""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request, user_hash: str, image_id: str):
        if not is_safe_id_segment(user_hash) or not is_safe_id_segment(image_id):
            return _picture_error(
                status.HTTP_400_BAD_REQUEST,
                "invalid picture id",
                "invalid picture id",
                errors.ERR_ASSET_NOT_FOUND,
            )

        img = UploadedImage.objects.filter(user_hash=user_hash, image_id=image_id).first()
        if not img or not img.file:
            return _picture_error(
                status.HTTP_400_BAD_REQUEST,
                "image not found",
                "can't get image",
                errors.ERR_ASSET_NOT_FOUND,
            )

        try:
            with img.file.open("rb") as fh:
                data = fh.read()
        except OSError:
            return _picture_error(
                status.HTTP_400_BAD_REQUEST,
                "image not found",
                "can't get image",
                errors.ERR_ASSET_NOT_FOUND,
            )

        mime = safe_img_content_type(data)
        if not mime:
            return _picture_error(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                "invalid image content",
                "invalid image content",
                errors.ERR_ASSET_NOT_FOUND,
            )

        etag = f'"{img.picture_key}"'
        if etag_matches(request.META.get("HTTP_IF_NONE_MATCH", ""), etag):
            resp = HttpResponse(status=status.HTTP_304_NOT_MODIFIED)
            resp["ETag"] = etag
            resp["Cache-Control"] = "max-age=604800"
            set_image_defense_headers(resp)
            return resp

        resp = HttpResponse(data, content_type=mime)
        resp["ETag"] = etag
        resp["Cache-Control"] = "max-age=604800"
        set_image_defense_headers(resp)
        return resp


class ImageProxyView(APIView):
    """GET /api/v1/img?src=<b64url>&sig=<hmac>[&exp=<ts>] — signed external image proxy."""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request):
        src = request.GET.get("src", "").strip()
        sig = request.GET.get("sig", "").strip()
        exp = request.GET.get("exp", "").strip()

        target_url = verify_proxy_params(src, sig, exp)
        if not target_url:
            return _picture_error(
                status.HTTP_400_BAD_REQUEST,
                "invalid or expired image signature",
                "can't proxy image",
                errors.ERR_ASSET_NOT_FOUND,
            )

        etag = f'"v2:{src}"'
        if etag_matches(request.META.get("HTTP_IF_NONE_MATCH", ""), etag):
            resp = HttpResponse(status=status.HTTP_304_NOT_MODIFIED)
            resp["ETag"] = etag
            resp["Cache-Control"] = "max-age=2592000"
            set_image_defense_headers(resp)
            return resp

        try:
            data, mime = fetch_proxied_image(target_url)
        except ValueError as exc:
            return _picture_error(
                status.HTTP_400_BAD_REQUEST,
                str(exc),
                "can't proxy image",
                errors.ERR_ASSET_NOT_FOUND,
            )

        resp = HttpResponse(data, content_type=mime)
        resp["ETag"] = etag
        resp["Cache-Control"] = "max-age=2592000"
        set_image_defense_headers(resp)
        return resp


class AvatarView(APIView):
    """GET /avatar/<avatar_id> and /api/v1/avatar/<avatar_id> — deterministic identicon avatar."""

    permission_classes = [AllowAny]
    throttle_classes = [OpenRouteThrottle]

    def get(self, request, avatar_id: str):
        clean_id = avatar_id.removesuffix(".image").removesuffix(".svg")
        if not is_safe_id_segment(clean_id):
            return errors.error_response(
                status.HTTP_400_BAD_REQUEST,
                "invalid avatar id",
                "invalid avatar id",
                errors.ERR_ASSET_NOT_FOUND,
            )

        etag = f'"avatar:{clean_id}"'
        if etag_matches(request.META.get("HTTP_IF_NONE_MATCH", ""), etag):
            resp = HttpResponse(status=status.HTTP_304_NOT_MODIFIED)
            resp["ETag"] = etag
            resp["Cache-Control"] = "max-age=604800"
            return resp

        svg_bytes = generate_identicon_svg(clean_id)
        resp = HttpResponse(svg_bytes, content_type="image/svg+xml")
        resp["ETag"] = etag
        resp["Cache-Control"] = "max-age=604800"
        resp["X-Content-Type-Options"] = "nosniff"
        return resp

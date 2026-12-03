"""Views for serving Remark42 /web frontend assets and demo pages."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.clickjacking import xframe_options_exempt

from sites_app.models import CommentSite

_WEB_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
}
_TEMPLATED_EXTS = {".html", ".js", ".mjs"}
_REMARK_URL_PLACEHOLDER = b"{% REMARK_URL %}"
_DEMO_SITE_LITERAL = b'site_id:"remark"'


def _frontend_build_dirs() -> list[Path]:
    """Return configured directories that may contain Remark42's compiled frontend."""
    dirs: list[Path] = []
    web_root = getattr(settings, "PYREMARK42_WEB_ROOT", "")
    if web_root:
        p = Path(web_root)
        if p.is_dir():
            dirs.append(p)
    public_dir = getattr(settings, "PYREMARK42_REMARK42_FRONTEND_PUBLIC_DIR", None)
    if public_dir and Path(public_dir).is_dir():
        dirs.append(Path(public_dir))
    return dirs


def _has_remark42_frontend_build() -> bool:
    """Return True if a compiled Remark42 frontend (remark.mjs) is available."""
    return any((d / "remark.mjs").is_file() for d in _frontend_build_dirs())


def _safe_resolve(base: Path, rel_path: str) -> Path | None:
    """Resolve rel_path strictly inside base directory, preventing path traversal."""
    if "\x00" in rel_path or rel_path.startswith("/"):
        return None
    base_resolved = base.resolve()
    candidate = (base_resolved / rel_path).resolve()
    try:
        candidate.relative_to(base_resolved)
    except ValueError:
        return None
    if candidate.is_file():
        return candidate
    return None


def _lookup_web_file(rel_path: str) -> Path | None:
    """Resolve a /web asset across Remark42 frontend build, Remark42 webassets, and built-in JS."""
    search_dirs: list[Path] = list(_frontend_build_dirs())

    assets_dir = getattr(settings, "PYREMARK42_REMARK42_ASSETS_DIR", None)
    has_compiled = _has_remark42_frontend_build()
    if assets_dir and Path(assets_dir).is_dir():
        # Serve iframe.html from Remark42 webassets only when the compiled remark.mjs bundle exists
        if rel_path != "iframe.html" or has_compiled:
            search_dirs.append(Path(assets_dir))

    # Built-in fallback JS files (embed.js, remark.js)
    builtin_js = Path(settings.BASE_DIR) / "static" / "js"
    if builtin_js.is_dir():
        search_dirs.append(builtin_js)

    names = [rel_path]
    if rel_path.endswith(".js"):
        names.append(rel_path[:-3] + ".mjs")

    for d in search_dirs:
        for name in names:
            found = _safe_resolve(d, name)
            if found is not None:
                return found
    return None


_FALLBACK_FAVICON_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    b'<rect width="32" height="32" rx="6" fill="#2563eb"/>'
    b'<path d="M8 9h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2h-9l-5 4v-4H8'
    b'a2 2 0 0 1-2-2V11a2 2 0 0 1 2-2z" fill="#ffffff"/></svg>'
)


class FaviconView(View):
    """Serve /favicon.ico (from /web assets if present, else a lightweight SVG fallback)."""

    def get(self, request):
        file_path = _lookup_web_file("favicon.ico")
        if file_path is not None:
            resp = HttpResponse(file_path.read_bytes(), content_type="image/x-icon")
        else:
            resp = HttpResponse(_FALLBACK_FAVICON_SVG, content_type="image/svg+xml")
        resp["Cache-Control"] = "public, max-age=86400"
        return resp


class DemoView(View):
    """Serve the demo page for testing the PyRemark42 widget."""

    def get(self, request):
        site = CommentSite.objects.filter(is_active=True).first()
        site_id = site.effective_site_id if site else "remark"
        return render(request, "demo.html", {"site_id": site_id})


@method_decorator(xframe_options_exempt, name="dispatch")
class WebAssetView(View):
    """Serve /web/<path> mirroring Remark42's addFileServer + templatedFS.

    Supports running Remark42's own compiled frontend directly (from PYREMARK42_WEB_ROOT
    or ./remark42/frontend/apps/remark42/public) plus ./remark42/backend/app/webassets/assets,
    and falls back to the built-in iframe.html / embed.js / remark.js when no compiled
    frontend build is present.
    """

    def get(self, request, filename: str = "index.html"):
        if not filename or filename.endswith("/"):
            filename = (filename or "") + "index.html"

        # Built-in iframe fallback when Remark42 frontend hasn't been compiled
        if filename == "iframe.html" and not _has_remark42_frontend_build():
            return render(request, "widget/iframe.html", {})

        file_path = _lookup_web_file(filename)
        if file_path is None:
            raise Http404("Asset not found")

        data = file_path.read_bytes()
        ext = file_path.suffix.lower()

        if ext in _TEMPLATED_EXTS:
            configured_url = getattr(settings, "PYREMARK42_URL", "").rstrip("/")
            remark_url = (configured_url or f"{request.scheme}://{request.get_host()}").encode()
            data = data.replace(_REMARK_URL_PLACEHOLDER, remark_url)
            if ext == ".html" and _DEMO_SITE_LITERAL in data:
                site = CommentSite.objects.filter(is_active=True).first()
                if site:
                    quoted = json.dumps(site.effective_site_id).encode("utf-8")
                    data = data.replace(_DEMO_SITE_LITERAL, b"site_id:" + quoted)

        content_type = _WEB_CONTENT_TYPES.get(ext)
        if not content_type:
            guessed, _ = mimetypes.guess_type(str(file_path))
            content_type = guessed or "application/octet-stream"

        resp = HttpResponse(data, content_type=content_type)
        resp["X-Content-Type-Options"] = "nosniff"
        return resp

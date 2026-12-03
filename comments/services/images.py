"""Image validation, defense headers, signed image proxy, and identicon avatars.

Mirrors remark42/backend/app/rest/image_headers.go and rest/proxy/image.go.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import re
import socket
import time
from urllib.parse import urlparse

import requests
from django.conf import settings

from pyremark42.middleware import STRICT_API_CSP

SAFE_ID_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_PROXY_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB

_EXT_BY_MIME = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/bmp": "bmp",
    "image/x-icon": "ico",
}


def is_safe_id_segment(segment: str) -> bool:
    """Return True if segment contains only safe alphanumeric/hyphen/underscore chars."""
    return bool(segment and SAFE_ID_SEGMENT_RE.match(segment))


def safe_img_content_type(data: bytes) -> str | None:
    """Sniff image bytes against Remark42's strict image allowlist (no SVG/HTML/XML)."""
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    if data.startswith(b"\x00\x00\x01\x00"):
        return "image/x-icon"
    return None


def ext_for_mime(content_type: str) -> str:
    return _EXT_BY_MIME.get(content_type, "bin")


def set_image_defense_headers(response) -> None:
    """Apply Remark42's layered defense headers on image responses."""
    response["Content-Security-Policy"] = STRICT_API_CSP
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Disposition"] = 'inline; filename="image"'


def etag_matches(header: str, etag: str) -> bool:
    """Report whether an If-None-Match header matches etag (supports *, W/, comma lists)."""
    header = (header or "").strip()
    if not header:
        return False
    if header == "*":
        return True
    for raw in header.split(","):
        tag = raw.strip()
        if tag.startswith("W/"):
            tag = tag[2:]
        if tag == etag:
            return True
    return False


def _proxy_secret() -> bytes:
    secret = getattr(settings, "PYREMARK42_JWT_SECRET", None) or settings.SECRET_KEY
    return secret.encode("utf-8")


def sign_proxy_params(target_url: str, expires: int | None = None) -> tuple[str, str]:
    """Return (src_b64url, hmac_sig) for /api/v1/img?src=...&sig=..."""
    src_b64 = base64.urlsafe_b64encode(target_url.encode("utf-8")).decode("ascii")
    msg = f"{src_b64}:{expires}" if expires is not None else src_b64
    sig = hmac.new(_proxy_secret(), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    return src_b64, sig


def verify_proxy_params(src_b64: str, sig: str, exp_raw: str = "") -> str | None:
    """Verify HMAC signature (and optional expiry) and decode target URL."""
    if not src_b64 or not sig:
        return None
    if exp_raw:
        try:
            exp = int(exp_raw)
        except ValueError:
            return None
        if exp < int(time.time()):
            return None
        msg = f"{src_b64}:{exp}"
    else:
        msg = src_b64

    expected = hmac.new(_proxy_secret(), msg.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None

    try:
        padded = src_b64 + "=" * (-len(src_b64) % 4)
        url = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:
        return None

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return url


_PRIVATE_V4_NETWORKS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("168.63.129.16/32"),  # Azure WireServer
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local / cloud metadata
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),  # IETF protocol assignments
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),  # Benchmarking
    ipaddress.ip_network("240.0.0.0/4"),  # Reserved / broadcast
)
_PRIVATE_V6_NETWORKS = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("64:ff9b:1::/48"),  # Local-use NAT64
)
_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_IPV4_TRANSLATED = ipaddress.ip_network("::ffff:0:0:0/96")
_IPV4_COMPAT = ipaddress.ip_network("::/96")
_SIX_TO_FOUR = ipaddress.ip_network("2002::/16")


def is_private_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address | str | None) -> bool:
    """Return True if addr is in any private/internal range (Remark42 safehttp.IsPrivateIP)."""
    if addr is None:
        return False
    if isinstance(addr, str):
        try:
            addr = ipaddress.ip_address(addr.split("%")[0])
        except ValueError:
            return False

    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return is_private_ip(addr.ipv4_mapped)
        if any(addr in net for net in _PRIVATE_V6_NETWORKS):
            return True
        packed = addr.packed
        # Extract embedded IPv4 from NAT64 (64:ff9b::/96), IPv4-translated (::ffff:0:0/96),
        # IPv4-compatible (::/96), or 6to4 (2002::/16, bytes 2..6).
        if addr in _NAT64_WELL_KNOWN or addr in _IPV4_TRANSLATED or addr in _IPV4_COMPAT:
            return is_private_ip(ipaddress.IPv4Address(packed[12:16]))
        if addr in _SIX_TO_FOUR:
            return is_private_ip(ipaddress.IPv4Address(packed[2:6]))
        return False

    return any(addr in net for net in _PRIVATE_V4_NETWORKS)


def is_public_host(hostname: str) -> bool:
    """Return True if every resolved IP for hostname is globally routable (SSRF guard)."""
    if not hostname:
        return False
    try:
        ascii_host = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    try:
        infos = socket.getaddrinfo(ascii_host, None)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0].split("%")[0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if is_private_ip(addr):
            return False
    return True


def fetch_proxied_image(target_url: str, timeout: float = 5.0) -> tuple[bytes, str]:
    """Safely fetch an external image with SSRF checks and strict MIME sniffing."""
    parsed = urlparse(target_url)
    if parsed.scheme not in ("http", "https") or not is_public_host(parsed.hostname or ""):
        raise ValueError("image host is not allowed")

    resp = requests.get(target_url, timeout=timeout, stream=True, allow_redirects=False)
    try:
        if resp.status_code != 200:
            raise ValueError(f"upstream returned status {resp.status_code}")
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=16384):
            total += len(chunk)
            if total > MAX_PROXY_IMAGE_BYTES:
                raise ValueError("image exceeds max proxy size")
            chunks.append(chunk)
        data = b"".join(chunks)
    finally:
        resp.close()

    mime = safe_img_content_type(data)
    if not mime:
        raise ValueError("upstream content is not an allowed image type")
    return data, mime


def generate_identicon_svg(seed: str) -> bytes:
    """Generate a deterministic 5x5 symmetric geometric SVG identicon for an avatar ID."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    r, g, b = 60 + (digest[0] % 150), 60 + (digest[1] % 150), 60 + (digest[2] % 150)
    fg = f"#{r:02x}{g:02x}{b:02x}"
    bg = "#f0f2f5"

    rects: list[str] = [f'<rect width="64" height="64" fill="{bg}"/>']
    cell = 10
    pad = 7
    bit_idx = 0
    for row in range(5):
        for col in range(3):
            byte = digest[3 + (bit_idx // 8)]
            if byte & (1 << (bit_idx % 8)):
                x1 = pad + col * cell
                y = pad + row * cell
                rects.append(f'<rect x="{x1}" y="{y}" width="{cell}" height="{cell}" fill="{fg}"/>')
                mirror_col = 4 - col
                if mirror_col != col:
                    x2 = pad + mirror_col * cell
                    rects.append(
                        f'<rect x="{x2}" y="{y}" width="{cell}" height="{cell}" fill="{fg}"/>'
                    )
            bit_idx += 1

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
        + "".join(rects)
        + "</svg>"
    )
    return svg.encode("utf-8")


_IMG_SRC_RE = re.compile(r'(<img\b[^>]*?\bsrc=")([^"]+)(")', re.IGNORECASE)
_PICTURE_PATH_RE = re.compile(r"/api/v1/picture/([A-Za-z0-9_-]{1,64})/([A-Za-z0-9._-]{1,128})")


def extract_picture_ids(comment_html: str) -> list[str]:
    """Return unique 'user_hash/image_id' references found in <img> src attributes."""
    seen: list[str] = []
    for _, src_raw, _ in _IMG_SRC_RE.findall(comment_html or ""):
        src = html.unescape(src_raw)
        m = _PICTURE_PATH_RE.search(src)
        if m:
            pic_id = f"{m.group(1)}/{m.group(2)}"
            if pic_id not in seen:
                seen.append(pic_id)
    return seen


def rewrite_external_images_to_proxy(
    comment_html: str,
    base_url: str,
    *,
    expires: int | None = None,
) -> str:
    """Rewrite external <img src="http(s)://..."> URLs into signed /api/v1/img proxy URLs."""
    if not comment_html:
        return comment_html
    prefix = base_url.rstrip("/")

    def _replace(match: re.Match[str]) -> str:
        before, src_raw, after = match.groups()
        src = html.unescape(src_raw).strip()
        if not src:
            return match.group(0)
        parsed = urlparse(src)
        if parsed.scheme not in ("http", "https"):
            return match.group(0)
        if "/api/v1/picture/" in parsed.path or "/api/v1/img" in parsed.path:
            return match.group(0)
        src_b64, sig = sign_proxy_params(src, expires=expires)
        if expires is not None:
            proxied = f"{prefix}/api/v1/img?src={src_b64}&exp={expires}&sig={sig}"
        else:
            proxied = f"{prefix}/api/v1/img?src={src_b64}&sig={sig}"
        return f"{before}{html.escape(proxied, quote=True)}{after}"

    return _IMG_SRC_RE.sub(_replace, comment_html)


def cleanup_orphan_pictures(site, author_id: str, candidate_ids: set[str]) -> int:
    """Delete UploadedImage records owned by author_id that no non-deleted comment references."""
    if not candidate_ids or not author_id:
        return 0
    from comments.models import PyRemark42Comment, UploadedImage

    removed = 0
    for pic_id in candidate_ids:
        if "/" not in pic_id:
            continue
        user_hash, image_id = pic_id.split("/", 1)
        img = UploadedImage.objects.filter(
            site=site, user_id=author_id, user_hash=user_hash, image_id=image_id
        ).first()
        if not img:
            continue
        still_used = PyRemark42Comment.objects.filter(
            page__site=site,
            is_deleted=False,
            is_removed=False,
            comment__contains=f"/api/v1/picture/{pic_id}",
        ).exists()
        if not still_used:
            if img.file:
                img.file.delete(save=False)
            img.delete()
            removed += 1
    return removed

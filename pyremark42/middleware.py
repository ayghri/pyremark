"""Django middleware implementing Remark42 security headers and request guards.

Mirrors remark42/backend/app/rest/api/middleware.go in an idiomatic Django style.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import parse_qsl, urlencode

from django.conf import settings
from django.http import HttpResponseForbidden

STRICT_API_CSP = "default-src 'none'; sandbox; frame-ancestors 'none'"
_IP_FORWARDING_META_KEYS = (
    "HTTP_X_REAL_IP",
    "HTTP_X_FORWARDED_FOR",
    "HTTP_CF_CONNECTING_IP",
)


def parse_trusted_proxies(
    entries: list[str] | tuple[str, ...] | str | None,
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Parse CIDR ranges or bare IPs into ip_network objects (Remark42 ParseTrustedProxies)."""
    if not entries:
        return []
    raw_items = (
        [e.strip() for e in entries.replace(",", " ").split()]
        if isinstance(entries, str)
        else [str(e).strip() for e in entries]
    )
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for item in raw_items:
        if not item:
            continue
        if item == "*":
            networks.append(ipaddress.ip_network("0.0.0.0/0"))
            networks.append(ipaddress.ip_network("::/0"))
        elif "/" in item:
            networks.append(ipaddress.ip_network(item, strict=False))
        else:
            addr = ipaddress.ip_address(item)
            if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
                addr = addr.ipv4_mapped
            prefix = 32 if isinstance(addr, ipaddress.IPv4Address) else 128
            networks.append(ipaddress.ip_network(f"{addr}/{prefix}", strict=False))
    return networks


def trusts_any_peer(
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    """Return True if any configured trusted proxy network matches all addresses (/0)."""
    return any(net.prefixlen == 0 for net in networks)


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    s = (raw or "").strip()
    if not s:
        return None
    # Strip bracketed IPv6 host:port or IPv4 host:port
    if s.startswith("["):
        end = s.find("]")
        if end != -1:
            s = s[1:end]
    elif s.count(":") == 1:
        s = s.split(":", 1)[0]
    try:
        return ipaddress.ip_address(s.split("%")[0])
    except ValueError:
        return None


def _ip_in_networks(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    candidates = [addr]
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        candidates.append(addr.ipv4_mapped)
    return any(c.version == net.version and c in net for c in candidates for net in networks)


def resolve_real_ip(
    remote_addr: str,
    x_real_ip: str,
    x_forwarded_for: str,
    trusted_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> str:
    """Resolve client IP honoring forwarding headers ONLY from trusted_networks.

    Mirrors remark42/backend/app/rest/api/middleware.go realIPMiddleware:
    - When trusted_networks is empty (legacy mode), honors X-Real-IP then leftmost XFF.
    - When trusted_networks is set:
      * If peer is untrusted (or unparseable), ignores all forwarding headers and returns peer.
      * If peer is trusted, uses valid X-Real-IP if present, else walks X-Forwarded-For
        right-to-left stopping at the first non-trusted IP (falling back to peer on malformed).
    """
    peer_ip = _parse_ip(remote_addr)
    bare_peer = str(peer_ip) if peer_ip is not None else remote_addr

    if not trusted_networks:
        if x_real_ip and _parse_ip(x_real_ip) is not None:
            return x_real_ip.strip()
        if x_forwarded_for:
            first = x_forwarded_for.split(",")[0].strip()
            if first:
                return first
        return bare_peer

    if peer_ip is None or not _ip_in_networks(peer_ip, trusted_networks):
        return bare_peer

    # Trusted proxy peer: prefer valid X-Real-IP
    if x_real_ip and _parse_ip(x_real_ip) is not None:
        return x_real_ip.strip()

    # Otherwise walk X-Forwarded-For right-to-left past trusted proxies
    if x_forwarded_for:
        parts = [p.strip() for p in x_forwarded_for.split(",")]
        chosen: str | None = None
        for entry in reversed(parts):
            parsed = _parse_ip(entry)
            if parsed is None:
                return bare_peer
            chosen = entry
            if not _ip_in_networks(parsed, trusted_networks):
                return entry
        if chosen is not None:
            return chosen

    return bare_peer


PERMISSIONS_POLICY = (
    "accelerometer=(), autoplay=(), camera=(), cross-origin-isolated=(), "
    "display-capture=(), encrypted-media=(), fullscreen=(), geolocation=(), "
    "gyroscope=(), keyboard-map=(), magnetometer=(), microphone=(), midi=(), "
    "payment=(), picture-in-picture=(), publickey-credentials-get=(), "
    "screen-wake-lock=(), sync-xhr=(), usb=(), xr-spatial-tracking=(), "
    "clipboard-read=(), clipboard-write=(), gamepad=(), hid=(), "
    "idle-detection=(), serial=(), unload=(), "
    "window-management=()"
)


class Remark42SecurityMiddleware:
    """Enforce Remark42 request guards and response security headers."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path

        # 0. realIPMiddleware: enforce TRUSTED_PROXIES and strip spoofed forwarding headers
        trusted_cfg = getattr(settings, "PYREMARK42_TRUSTED_PROXIES", None)
        if trusted_cfg:
            trusted_nets = parse_trusted_proxies(trusted_cfg)
            if trusted_nets:
                resolved = resolve_real_ip(
                    request.META.get("REMOTE_ADDR", ""),
                    request.META.get("HTTP_X_REAL_IP", ""),
                    request.META.get("HTTP_X_FORWARDED_FOR", ""),
                    trusted_nets,
                )
                request.META["REMOTE_ADDR"] = resolved
                for hdr_key in _IP_FORWARDING_META_KEYS:
                    request.META.pop(hdr_key, None)

        # 1. ignoreQueryToken: never allow ?jwt= in query string
        if "jwt" in request.GET:
            cleaned = [
                (k, v) for k, v in parse_qsl(request.META.get("QUERY_STRING", "")) if k != "jwt"
            ]
            request.META["QUERY_STRING"] = urlencode(cleaned)
            request.GET = request.GET.copy()
            request.GET.pop("jwt", None)

        # 2. rejectEmbedded: refuse auth routes requested as <img>, <script>, <iframe>, etc.
        if path.startswith("/auth/"):
            sec_dest = request.META.get("HTTP_SEC_FETCH_DEST", "")
            if sec_dest not in ("", "empty", "document"):
                return HttpResponseForbidden("Access denied")

        # 3. rejectCrossSiteBasicAuth: block cross-site browser Basic auth on /api/v1/
        if path.startswith("/api/v1/"):
            auth_header = request.META.get("HTTP_AUTHORIZATION", "")
            if auth_header.lower().startswith("basic "):
                sec_site = request.META.get("HTTP_SEC_FETCH_SITE", "")
                origin = request.META.get("HTTP_ORIGIN", "")
                own_origin = f"{request.scheme}://{request.get_host()}"
                if sec_site == "cross-site" or (
                    origin and origin.rstrip("/").lower() != own_origin.rstrip("/").lower()
                ):
                    return HttpResponseForbidden("Access denied")

        response = self.get_response(request)

        # 4. Security headers matching Remark42
        response.setdefault("X-Content-Type-Options", "nosniff")
        response.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.setdefault("Permissions-Policy", PERMISSIONS_POLICY)

        if not getattr(settings, "PYREMARK42_DISABLE_SIGNATURE", False):
            response.setdefault("App-Name", "pyremark42")
            response.setdefault("App-Version", getattr(settings, "PYREMARK42_VERSION", "0.2.0"))

        if path.startswith("/api/v1/"):
            response.setdefault("Content-Security-Policy", STRICT_API_CSP)
        elif path.startswith("/web/"):
            ancestors = getattr(settings, "PYREMARK42_ALLOWED_ANCESTORS", [])
            if isinstance(ancestors, str):
                ancestors = [a.strip() for a in ancestors.replace(",", " ").split() if a.strip()]
            frame_ancestors = " ".join(ancestors) if ancestors else "*"
            img_src = (
                "'self'" if getattr(settings, "PYREMARK42_EXTERNAL_IMAGE_PROXY", False) else "*"
            )
            csp = (
                f"default-src 'none'; base-uri 'none'; form-action 'none'; "
                f"connect-src 'self'; frame-src 'self' mailto:; img-src {img_src}; "
                f"script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                f"font-src 'none'; object-src 'none'; frame-ancestors {frame_ancestors};"
            )
            response.setdefault("Content-Security-Policy", csp)

        return response

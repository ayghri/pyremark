"""Conformance tests ported from Remark42 image header & safehttp SSRF suites.

Sources:
- remark42/backend/app/rest/image_headers_test.go
- remark42/backend/app/safehttp/safehttp_test.go
"""

from __future__ import annotations

import time

import pytest
from django.http import HttpResponse

from comments.services.images import (
    etag_matches,
    is_private_ip,
    safe_img_content_type,
    set_image_defense_headers,
    sign_proxy_params,
    verify_proxy_params,
)
from pyremark42.middleware import STRICT_API_CSP


class TestImageHeadersConformance:
    """Port of rest/image_headers_test.go."""

    @pytest.mark.parametrize(
        ("header", "etag", "want"),
        [
            ('"v2:abc"', '"v2:abc"', True),
            ('"x", "v2:abc"', '"v2:abc"', True),
            ('W/"v2:abc"', '"v2:abc"', True),
            ("*", '"v2:abc"', True),
            ('   "v2:abc"   ', '"v2:abc"', True),
            ('"v2:abcdef"', '"v2:abc"', False),
            ('"v2:ab"', '"v2:abc"', False),
            ('"abc"', '"v2:abc"', False),
            ("", '"v2:abc"', False),
            ('"v2:xyz"', '"v2:abc"', False),
        ],
    )
    def test_etag_matches(self, header, etag, want):
        assert etag_matches(header, etag) is want

    def test_set_image_defense_headers(self):
        resp = HttpResponse(b"ok")
        set_image_defense_headers(resp)
        assert resp["Content-Security-Policy"] == STRICT_API_CSP
        assert resp["X-Content-Type-Options"] == "nosniff"
        assert resp["Content-Disposition"] == 'inline; filename="image"'

    @pytest.mark.parametrize(
        ("body", "want_ct"),
        [
            (b"", None),
            (b"\x89PNG\r\n\x1a\n", "image/png"),
            (b"\xff\xd8\xff\xe0\x00\x10JFIF\x00", "image/jpeg"),
            (b"GIF89a", "image/gif"),
            (b"GIF87a", "image/gif"),
            (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
            (b"BM\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00", "image/bmp"),
            (b"\x00\x00\x01\x00\x01\x00", "image/x-icon"),
            (b"<!DOCTYPE html><html></html>", None),
            (b"<body><img></body>", None),
            (b"hello world", None),
            (bytes([0x00, 0x01, 0x02, 0x03, 0x04]), None),
            (
                b'<?xml version="1.0"?>'
                b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
                None,
            ),
            (b'<svg xmlns="http://www.w3.org/2000/svg" width="10"></svg>', None),
        ],
    )
    def test_safe_img_content_type(self, body, want_ct):
        got = safe_img_content_type(body)
        assert got == want_ct
        if got is not None:
            assert ";" not in got

    def test_proxy_signature_expiry_and_tampering(self):
        now = int(time.time())
        src, sig = sign_proxy_params("https://cdn.example.com/a.png", expires=now + 60)
        assert verify_proxy_params(src, sig, str(now + 60)) == "https://cdn.example.com/a.png"
        assert verify_proxy_params(src, sig, str(now + 61)) is None

        src_exp, sig_exp = sign_proxy_params("https://cdn.example.com/a.png", expires=now - 5)
        assert verify_proxy_params(src_exp, sig_exp, str(now - 5)) is None

        # Non-HTTP scheme rejected even with valid signature
        src_js, sig_js = sign_proxy_params("file:///etc/passwd")
        assert verify_proxy_params(src_js, sig_js) is None


class TestSafeHTTPPrivateIPConformance:
    """Port of safehttp/safehttp_test.go: exact private/internal IP range boundaries."""

    @pytest.mark.parametrize(
        "ip_str",
        [
            "0.0.0.0",
            "0.0.0.1",
            "0.255.255.255",
            "::",
            "::ffff:0.0.0.0",
            "10.0.0.0",
            "10.255.255.255",
            "::ffff:10.0.0.1",
            "172.16.0.0",
            "172.31.255.255",
            "::ffff:172.16.0.1",
            "192.168.0.0",
            "192.168.255.255",
            "::ffff:192.168.1.1",
            "100.64.0.0",
            "100.127.255.255",
            "::ffff:100.64.0.1",
            "127.0.0.0",
            "127.255.255.255",
            "::ffff:127.0.0.1",
            "169.254.0.0",
            "169.254.255.255",
            "::ffff:169.254.1.1",
            "168.63.129.16",
            "::ffff:168.63.129.16",
            "192.0.0.0",
            "192.0.0.255",
            "::ffff:192.0.0.192",
            "198.18.0.0",
            "198.19.255.255",
            "::ffff:198.19.0.10",
            "240.0.0.0",
            "255.255.255.255",
            "::ffff:240.0.0.10",
            "::1",
            "fc00::",
            "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
            "fe80::",
            "febf:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
            # IPv6 forms carrying private IPv4: NAT64, IPv4-translated, IPv4-compatible, 6to4
            "64:ff9b::a00:1",
            "64:ff9b::127.0.0.1",
            "64:ff9b::169.254.169.254",
            "64:ff9b::100.64.0.1",
            "64:ff9b::198.18.0.1",
            "::ffff:0:10.0.0.1",
            "::ffff:0:127.0.0.1",
            "::2",
            "::10.0.0.1",
            "::127.0.0.1",
            "2002:a00:1::",
            "2002:a9fe:a9fe::1",
            "2002:c612:1::",
            "2002:a00:101::",
            # Local-use NAT64
            "64:ff9b:1::",
            "64:ff9b:1::808:808",
            "64:ff9b:1:ffff:ffff:ffff:ffff:ffff",
        ],
    )
    def test_private_ips_refused(self, ip_str):
        assert is_private_ip(ip_str) is True, f"{ip_str} must be refused"

    @pytest.mark.parametrize(
        "ip_str",
        [
            "1.0.0.0",
            "8.8.8.8",
            "1.1.1.1",
            "::ffff:8.8.8.8",
            "9.255.255.255",
            "11.0.0.0",
            "172.15.255.255",
            "172.32.0.0",
            "192.167.255.255",
            "192.169.0.0",
            "100.63.255.255",
            "100.128.0.0",
            "126.255.255.255",
            "128.0.0.0",
            "169.253.255.255",
            "169.255.0.0",
            "168.63.129.15",
            "168.63.129.17",
            "191.255.255.255",
            "192.0.1.0",
            "198.17.255.255",
            "198.20.0.0",
            "203.0.113.1",
            "239.255.255.255",
            "224.0.0.1",
            "fbff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
            "fe00::",
            "fe7f:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
            "fec0::",
            "ff02::1",
            "ff01::1",
            "2001:db8::1",
            # IPv6 carrying public IPv4
            "64:ff9b::8.8.8.8",
            "::ffff:0:8.8.8.8",
            "::8.8.8.8",
            "2002:808:808::",
            "2002:808:a00::",
            "64:ff9b:0:0:0:1::",
            "64:ff9b:0:ffff::",
            "64:ff9b:2::",
            "2001::1",
            "2003::1",
        ],
    )
    def test_public_ips_allowed(self, ip_str):
        assert is_private_ip(ip_str) is False, f"{ip_str} must be allowed"

    def test_none_and_invalid_ip(self):
        assert is_private_ip(None) is False
        assert is_private_ip("not-an-ip") is False

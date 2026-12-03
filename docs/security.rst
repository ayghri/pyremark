Security Architecture
=====================

PyRemark42 mirrors Remark42's defense-in-depth security model across middleware,
authentication, content sanitization, image handling, and moderation.

Middleware Guards (``Remark42SecurityMiddleware``)
--------------------------------------------------

Mounted near the top of ``MIDDLEWARE`` in ``pyremark42/settings.py``:

1. **Trusted-proxy real IP resolution (``PYREMARK42_TRUSTED_PROXIES``)**:

   - When ``PYREMARK42_TRUSTED_PROXIES`` is configured, ``X-Real-IP`` and
     ``X-Forwarded-For`` are honored **only** when ``REMOTE_ADDR`` belongs to a trusted
     CIDR/IP (walking ``X-Forwarded-For`` right-to-left past trusted proxies and falling
     back to the socket peer on malformed entries).
   - ``REMOTE_ADDR`` is pinned to the resolved IP, and ``HTTP_X_REAL_IP``,
     ``HTTP_X_FORWARDED_FOR``, and ``HTTP_CF_CONNECTING_IP`` are stripped from
     ``request.META`` so downstream code can never read spoofed headers.

2. **Query-string JWT stripping (``ignoreQueryToken``)**:

   - Any ``?jwt=...`` query parameter is stripped from ``QUERY_STRING`` and ``request.GET``
     before reaching views so tokens in URLs can never authenticate a caller or leak via
     logs/referrers.

3. **Embedded auth route blocking (``rejectEmbedded``)**:

   - Requests to ``/auth/*`` with ``Sec-Fetch-Dest`` outside ``("", "empty", "document")``
     (such as ``image``, ``script``, ``style``, ``iframe``, ``audio``, ``video``) are
     rejected with ``403 Forbidden``.

4. **Cross-site Basic Auth blocking (``rejectCrossSiteBasicAuth``)**:

   - Requests to ``/api/v1/*`` carrying ``Authorization: Basic ...`` with
     ``Sec-Fetch-Site: cross-site`` or a mismatched ``Origin`` header are rejected with
     ``403 Forbidden``.

5. **Method safety on side-effecting ``GET`` endpoints (``rejectHead``)**:

   - ``HEAD /api/v1/admin/deleteme`` and ``HEAD /email/unsubscribe.html`` return
     ``405 Method Not Allowed`` without executing deletions or unsubscribes.
   - ``GET`` and ``HEAD`` on ``/email/login.html`` and ``/email/subscribe.html`` render
     confirmation pages with ``Referrer-Policy: no-referrer`` and
     ``frame-ancestors 'none'`` and never consume one-time tokens; only ``POST`` redeems
     them.

Response Security Headers & CSP
-------------------------------

Every response includes:

- ``X-Content-Type-Options: nosniff``
- ``Referrer-Policy: strict-origin-when-cross-origin``
- ``Permissions-Policy`` disabling sensitive browser APIs (camera, microphone, geolocation,
  payment, USB, etc.)
- ``App-Name: pyremark42`` and ``App-Version`` (unless ``PYREMARK42_DISABLE_SIGNATURE=True``)

Route-specific ``Content-Security-Policy`` headers:

- **``/api/v1/*`` (JSON, RSS, API)**: ``default-src 'none'; sandbox; frame-ancestors 'none'``
- **``/web/*`` (Widget iframe & assets)**: restricts ``default-src 'none'``,
  ``base-uri 'none'``, ``form-action 'none'``, ``connect-src 'self'``,
  ``object-src 'none'``, ``frame-ancestors <PYREMARK42_ALLOWED_ANCESTORS or *>``, and
  ``img-src 'self'`` when ``PYREMARK42_EXTERNAL_IMAGE_PROXY=True`` (otherwise ``*``).
- **``/api/v1/picture/*`` & ``/api/v1/img``**: served with ``X-Content-Type-Options: nosniff``
  and strict image-only ``Content-Type`` verified by magic bytes.

HTML & MathML Sanitization
--------------------------

- All rendered Markdown HTML is sanitized via ``nh3`` against an explicit Remark42 UGC tag
  and attribute allowlist, enforcing ``rel="nofollow ugc"`` on links and restricting URL
  schemes to ``http``, ``https``, and ``mailto``.
- Server-side LaTeX math (``latex2mathml``) is converted after Markdown escaping and
  sanitized separately against a strict MathML-only tag/attribute allowlist (no
  ``javascript:`` URIs, event handlers, or arbitrary HTML injection).
- Markdown links and images with relative destinations are rejected during validation.

Image Upload & Proxy SSRF Protection
------------------------------------

- **Uploads (``POST /api/v1/picture``)**:

  - Restricted to authenticated non-anonymous users when ``site.max_image_size > 0``.
  - Validated strictly by binary magic bytes (PNG, JPEG, GIF, WebP only; SVG/HTML/scripts
    are rejected regardless of extension or ``Content-Type`` header).
  - ``/api/v1/preview`` rejects references to non-existent uploaded pictures with
    ``400`` (``ERR_IMG_NOT_FOUND = 20``).
  - Editing out or deleting a comment automatically deletes author-owned orphan
    ``UploadedImage`` records no longer referenced by any active comment on the site.

- **External image proxy (``GET /api/v1/img``) & title fetcher**:

  - Every ``/api/v1/img`` request requires a valid HMAC-SHA256 signature (``sig``) over the
    base64url-encoded target URL (plus optional ``exp`` timestamp for previews).
  - Outbound fetches resolve DNS first and refuse any private, loopback, link-local, CGNAT,
    cloud metadata (``169.254.0.0/16``), Azure WireServer (``168.63.129.16``), IPv4-mapped,
    NAT64 (``64:ff9b::/96``), or 6to4 private IP ranges, disable redirects, cap body size,
    and verify image magic bytes before streaming.

Moderation & Tree-Aware Counting Integrity
------------------------------------------

- Comment visibility and counts are computed via iterative BFS from public roots
  (``is_public=True``).
- Unapproved comments (``is_public=False``) are never traversable for public viewers:
  approved replies beneath an unapproved parent are neither exposed in public feeds/trees
  nor counted in ``Page.comment_count`` or ``/api/v1/count`` / ``/api/v1/find``.
- Corrupted orphan rows and cyclic parent references are safely ignored without causing
  recursion errors or inflated counts.

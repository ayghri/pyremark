Settings Reference
==================

PyRemark42 loads environment variables from ``.env`` (via ``python-dotenv``) in
``pyremark42/settings.py``. Boolean environment variables treat ``true``, ``1``, and
``yes`` (case-insensitive) as ``True`` and all other values as ``False``.

Core PyRemark42 Settings
------------------------

.. list-table::
   :header-rows: 1
   :widths: 30 14 16 40

   * - Setting / Env Variable
     - Type
     - Default
     - Description
   * - ``PYREMARK42_VERSION``
     - ``str``
     - ``"0.2.0"``
     - Version string exposed in ``/api/v1/config`` and the ``App-Version`` response header.
   * - ``PYREMARK42_URL``
     - ``str``
     - ``""``
     - Canonical public base URL (trailing slash stripped), e.g.
       ``https://comments.example.com``. Used for ``{% REMARK_URL %}`` asset substitution,
       signed email links, and image proxy URLs. Falls back to the incoming request host when
       empty.
   * - ``PYREMARK42_JWT_SECRET``
     - ``str``
     - ``SECRET_KEY``
     - HMAC secret for signing Remark42 JWTs, email action tokens, GDPR ``deleteme`` tokens,
       and ``/api/v1/img`` proxy signatures.
   * - ``PYREMARK42_JWT_TTL``
     - ``int``
     - ``604800`` (7 days)
     - Lifetime of issued Remark42 session JWTs in seconds.
   * - ``PYREMARK42_SEND_JWT_HEADER``
     - ``bool``
     - ``False``
     - When ``True``, sends and accepts the ``X-JWT`` header in addition to cookies, and
       advertises ``send_jwt_header: true`` in ``/api/v1/config``.
   * - ``PYREMARK42_WEB_ROOT``
     - ``str``
     - ``""``
     - Optional filesystem directory containing compiled Remark42 frontend assets to serve
       from ``/web/*``. When unset or missing a file, falls back to built-in widgets.
   * - ``PYREMARK42_ALLOWED_ANCESTORS``
     - ``list[str]`` (comma-separated env)
     - ``[]`` (``*``)
     - Origins allowed in the ``frame-ancestors`` CSP directive on ``/web/*`` responses (e.g.
       ``https://blog.example.com,https://docs.example.com``). Defaults to ``*`` when empty.
   * - ``PYREMARK42_TRUSTED_PROXIES``
     - ``list[str]`` (comma-separated env)
     - ``[]``
     - Trusted reverse-proxy CIDRs or bare IPs (e.g. ``127.0.0.1/32,10.0.0.0/8,::1`` or
       ``*`` for any peer). When set, ``Remark42SecurityMiddleware`` resolves the true client
       IP from ``X-Real-IP`` / right-to-left ``X-Forwarded-For`` only when the peer belongs
       to a trusted network, pins ``REMOTE_ADDR``, and strips forwarding headers.
   * - ``PYREMARK42_ADMIN_PASSWD``
     - ``str``
     - ``""``
     - Optional shared password enabling HTTP Basic Auth
       (``Authorization: Basic admin:<password>``) on admin endpoints. Disabled when empty.
       Cross-site Basic Auth requests from browsers are always rejected with ``403``.
   * - ``PYREMARK42_AUTO_FETCH_TITLE``
     - ``bool``
     - ``False``
     - When ``True``, automatically fetches the HTML ``<title>`` of a post URL (with SSRF
       host validation) when a new comment is created with an empty title.
   * - ``PYREMARK42_EXTERNAL_IMAGE_PROXY``
     - ``bool``
     - ``False``
     - When ``True``, rewrites external ``<img src="http(s)://...">`` URLs in previews
       (30-minute expiring signature), created comments, and edited comments to HMAC-signed
       ``/api/v1/img`` proxy URLs, and tightens ``/web/*`` CSP ``img-src`` to ``'self'``.
   * - ``PYREMARK42_DISABLE_SIGNATURE``
     - ``bool``
     - ``False``
     - When ``True``, omits the ``App-Name: pyremark42`` and ``App-Version`` response headers.
   * - ``PYREMARK42_ENABLE_THROTTLING``
     - ``bool``
     - ``False``
     - Enables DRF rate limiting across Remark42 API endpoints.

Rate Limiting (Throttling) Settings
-----------------------------------

Active when ``PYREMARK42_ENABLE_THROTTLING=True``:

.. list-table::
   :header-rows: 1
   :widths: 32 16 52

   * - Env Variable
     - Default
     - Scope
   * - ``PYREMARK42_THROTTLE_OPEN``
     - ``"600/min"``
     - Public read endpoints (``remark42_open``).
   * - ``PYREMARK42_THROTTLE_UPDATE``
     - ``"60/min"``
     - Mutating user endpoints such as comment creation, edits, votes, and uploads
       (``remark42_update``).
   * - ``PYREMARK42_THROTTLE_AUTH``
     - ``"120/min"``
     - Authentication endpoints (``remark42_auth``).
   * - ``PYREMARK42_THROTTLE_ADMIN``
     - ``"600/min"``
     - Administrative moderation and migration endpoints (``remark42_admin``).

Django, CORS & Media Settings
-----------------------------

.. list-table::
   :header-rows: 1
   :widths: 30 22 48

   * - Setting / Env Variable
     - Default
     - Description
   * - ``SECRET_KEY``
     - ``"django-insecure-..."``
     - Standard Django cryptographic signing key. Must be overridden in production.
   * - ``DEBUG``
     - ``True``
     - Enables Django debug mode and dev static/media serving. Set to ``False`` in production.
   * - ``ALLOWED_HOSTS``
     - ``["localhost", "127.0.0.1"]``
     - Comma-separated list of allowed HTTP ``Host`` header values.
   * - ``CORS_ALLOW_ALL_ORIGINS``
     - ``True``
     - Allow cross-origin credentialed requests from any origin. Set ``False`` and populate
       ``CORS_ALLOWED_ORIGINS`` to lock down origins.
   * - ``CORS_ALLOW_CREDENTIALS``
     - ``True``
     - Required for Remark42 ``JWT`` and ``XSRF-TOKEN`` cookies.
   * - ``MEDIA_ROOT`` / ``MEDIA_URL``
     - ``BASE_DIR / "media"`` / ``"media/"``
     - Storage location for uploaded comment images (``UploadedImage``).
   * - ``STATIC_ROOT`` / ``STATIC_URL``
     - ``BASE_DIR / "staticfiles"`` / ``"static/"``
     - Collected static assets directory and URL prefix.
   * - ``COMMENTS_XTD_SALT``
     - ``"pyremark42-comments-salt"``
     - Salt used by ``django-comments-xtd``.
   * - ``COMMENTS_XTD_MAX_THREAD_LEVEL``
     - ``500``
     - Hard ceiling on comment reply nesting depth.

Email / SMTP Settings
---------------------

When ``EMAIL_HOST`` is empty, PyRemark42 uses Django's ``console.EmailBackend`` (printing
login tokens and reply notifications to stdout). When ``EMAIL_HOST`` is set, SMTP is
configured automatically:

.. list-table::
   :header-rows: 1
   :widths: 28 22 50

   * - Env Variable
     - Default
     - Description
   * - ``DEFAULT_FROM_EMAIL``
     - ``"noreply@localhost"``
     - Sender address for login tokens, verification links, and reply/admin notifications.
   * - ``EMAIL_HOST``
     - ``""``
     - SMTP server hostname. Leaves console backend active when empty.
   * - ``EMAIL_PORT``
     - ``587``
     - SMTP server port.
   * - ``EMAIL_USE_TLS``
     - ``True``
     - Enable STARTTLS on SMTP connections.
   * - ``EMAIL_HOST_USER``
     - ``""``
     - SMTP authentication username.
   * - ``EMAIL_HOST_PASSWORD``
     - ``""``
     - SMTP authentication password.

OAuth2 / ``django-allauth`` Settings
------------------------------------

Credentials for the four pre-installed ``django-allauth`` providers:

- ``GOOGLE_CLIENT_ID`` / ``GOOGLE_CLIENT_SECRET``
- ``GITHUB_CLIENT_ID`` / ``GITHUB_CLIENT_SECRET``
- ``DISCORD_CLIENT_ID`` / ``DISCORD_CLIENT_SECRET``
- ``TWITTER_CLIENT_ID`` / ``TWITTER_CLIENT_SECRET``

Key ``django-allauth`` settings in ``pyremark42/settings.py``:

- ``LOGIN_REDIRECT_URL = "/auth/oauth/complete"`` — bridges allauth sessions to Remark42
  JWT/XSRF cookies.
- ``SOCIALACCOUNT_LOGIN_ON_GET = True`` — starts OAuth directly from the popup redirect.
- ``SOCIALACCOUNT_AUTO_SIGNUP = True`` — creates Django user records automatically on first
  social login.

Per-Site Settings (``CommentSite`` Model)
-----------------------------------------

Each website served by PyRemark42 is configured via **Django Admin -> Sites App -> Comment
Sites** (``sites_app.models.CommentSite``):

Identity & Access
^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 28 18 54

   * - Field
     - Default
     - Description
   * - ``name``
     - *(required)*
     - Human-readable site display name.
   * - ``domain``
     - *(required, unique)*
     - Primary hostname (e.g. ``blog.example.com``). Automatically added to
       ``allowed_domains``.
   * - ``site_id``
     - Auto (``api_key``)
     - Remark42 ``site`` identifier passed in query parameters and ``remark_config.site_id``.
   * - ``api_key``
     - Auto-generated
     - Unique random key (also accepted as a fallback ``site`` identifier).
   * - ``allowed_domains``
     - ``[domain]``
     - JSON list of allowed domains (supports wildcards like ``*.example.com``) used for
       redirect validation and title-fetch SSRF checks.
   * - ``is_active``
     - ``True``
     - Deactivating a site makes all API calls for it return ``ERR_SITE_NOT_FOUND``.
   * - ``enabled_oauth_providers``
     - ``[]``
     - JSON list of enabled allauth provider IDs (e.g. ``["google", "github", "discord"]``).
   * - ``anonymous_comments_enabled``
     - ``True``
     - Allow anonymous login and commenting on this site.
   * - ``require_email_verification``
     - ``True``
     - Require email confirmation for email-based logins/subscriptions.

Commenting, Threading & Moderation
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 30 16 54

   * - Field
     - Default
     - Description
   * - ``moderation_enabled``
     - ``False``
     - Hold new comments as unapproved (``is_public=False``) until approved in Django Admin.
   * - ``auto_approve_authenticated``
     - ``True``
     - When ``moderation_enabled=True``, still auto-approve authenticated (non-anonymous)
       commenters.
   * - ``max_thread_level``
     - ``500``
     - Maximum reply nesting depth enforced by walking the full parent chain on comment
       creation.
   * - ``auto_close_days``
     - ``0``
     - Remark42 ``readonly_age``: automatically mark posts read-only N days after their
       first comment (``0`` disables).
   * - ``edit_duration``
     - ``300``
     - Seconds after posting during which authors may edit or delete their own comments
       (``0`` disables self-edit).
   * - ``admin_edit``
     - ``False``
     - Allow admins to edit their own comments after ``edit_duration`` has elapsed.
   * - ``min_comment_size``
     - ``0``
     - Minimum character count for raw comment text (``0`` = no minimum).
   * - ``max_comment_size``
     - ``4096``
     - Maximum character count for raw comment text.
   * - ``restricted_words``
     - ``[]``
     - JSON list of blocked word patterns (supports ``*`` wildcards, normalized against
       obfuscation and percent-encoding).

Voting & Scoring
^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 30 16 54

   * - Field
     - Default
     - Description
   * - ``low_score``
     - ``-5``
     - Score at or below which comments are visually collapsed/dimmed.
   * - ``critical_score``
     - ``-10``
     - Score at or below which comments are hidden.
   * - ``positive_score``
     - ``False``
     - Prevent comment score from dropping below ``0``.
   * - ``max_votes``
     - ``-1``
     - Maximum total votes per comment (``-1`` = unlimited).
   * - ``anon_vote``
     - ``False``
     - Allow anonymous users to vote on comments.
   * - ``restrict_same_ip_votes``
     - ``False``
     - Prevent multiple accounts from the same IP (IPv4 exact / IPv6 ``/64``) voting on the
       same comment.
   * - ``same_ip_vote_duration``
     - ``0``
     - Cooldown in seconds before the same IP may vote again on a comment (``0`` = forever).

Formatting, Media, Notifications & Appearance
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 30 16 54

   * - Field
     - Default
     - Description
   * - ``disable_fancy_text_formatting``
     - ``False``
     - Disable SmartyPants typographic quote/dash conversions in Markdown rendering.
   * - ``emoji_enabled``
     - ``False``
     - Advertised in ``/api/v1/config`` for frontend emoji picker support.
   * - ``simple_view``
     - ``False``
     - Advertised in ``/api/v1/config`` for Remark42's minimal UI mode.
   * - ``max_image_size``
     - ``5242880`` (5 MB)
     - Maximum uploaded image size in bytes (``0`` disables image uploads).
   * - ``email_notifications``
     - ``True``
     - Enable reply email notifications for subscribed users.
   * - ``admin_email``
     - ``""``
     - Admin contact address (shown in ``/api/v1/config`` and used for admin notifications).
   * - ``notify_admin_email``
     - ``False``
     - Email ``admin_email`` whenever a new public comment is posted.
   * - ``notify_webhook_url``
     - ``""``
     - Webhook URL receiving JSON POST payloads on new public comments.
   * - ``notify_webhook_headers``
     - ``{}``
     - Optional JSON dict of HTTP headers attached to webhook POST requests.
   * - ``notify_slack_webhook_url``
     - ``""``
     - Slack incoming webhook URL for admin comment notifications.
   * - ``default_theme``
     - ``"light"``
     - Default widget theme: ``"light"``, ``"dark"``, or ``"auto"``.
   * - ``custom_css``
     - ``""``
     - Optional custom CSS stored per site.

Per-Page Overrides (``Page`` Model)
-----------------------------------

Individual thread pages (``pages.models.Page``) support overriding site defaults in Django
Admin or via ``PUT /api/v1/admin/readonly``:

- ``comments_enabled`` (default ``True``): disable commenting on a single post.
- ``anonymous_comments_enabled`` (default ``None``): override the site's anonymous comment
  setting (``True`` / ``False`` / inherit when ``None``).
- ``read_only`` (default ``False``): explicitly lock the post as read-only.
- ``auto_closed`` (default ``False``): mark the post closed automatically.

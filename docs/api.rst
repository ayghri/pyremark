REST API Reference
==================

PyRemark42 implements Remark42's HTTP API contract under ``/api/v1/``, ``/auth/``,
``/email/``, ``/web/``, and ``/avatar/``.

Error Format & Codes
--------------------

All error responses follow Remark42's JSON envelope:

.. code-block:: json

   {
     "error": "human-readable error",
     "details": "operation context",
     "code": 4
   }

.. list-table::
   :header-rows: 1
   :widths: 10 34 56

   * - Code
     - Constant
     - Meaning
   * - ``0``
     - ``ERR_INTERNAL``
     - Internal server error (e.g. broken orphan comment chain)
   * - ``1``
     - ``ERR_COMMENT_NOT_FOUND``
     - Comment not found
   * - ``2``
     - ``ERR_DECODE``
     - Malformed request payload or JSON
   * - ``3``
     - ``ERR_NO_ACCESS``
     - Unauthenticated or insufficient permissions
   * - ``4``
     - ``ERR_COMMENT_VALIDATION``
     - Empty/too short/too long text, invalid URL, relative link, or max depth exceeded
   * - ``5``
     - ``ERR_POST_NOT_FOUND``
     - Post URL not found
   * - ``6``
     - ``ERR_SITE_NOT_FOUND``
     - Site ID not found or inactive
   * - ``7``
     - ``ERR_USER_BLOCKED``
     - User is blocked on the site
   * - ``8``
     - ``ERR_READ_ONLY``
     - Post is read-only (flag or ``readonly_age``)
   * - ``9``
     - ``ERR_COMMENT_REJECTED``
     - Comment mutation rejected
   * - ``10``
     - ``ERR_COMMENT_EDIT_EXPIRED``
     - ``edit_duration`` window has expired
   * - ``11``
     - ``ERR_COMMENT_EDIT_CHANGED``
     - Comment with active replies cannot be edited
   * - ``12``
     - ``ERR_VOTE_REJECTED``
     - Vote rejected
   * - ``13``
     - ``ERR_VOTE_SELF``
     - Cannot vote on your own comment
   * - ``14``
     - ``ERR_VOTE_DBL``
     - Duplicate vote in the same direction
   * - ``15``
     - ``ERR_VOTE_MAX``
     - ``max_votes`` limit reached
   * - ``16``
     - ``ERR_VOTE_MIN_SCORE``
     - Minimum score floor reached (``positive_score``)
   * - ``17``
     - ``ERR_ACTION_REJECTED``
     - Action rejected (e.g. same-IP vote restriction)
   * - ``18``
     - ``ERR_ASSET_NOT_FOUND``
     - Requested asset or picture not found
   * - ``19``
     - ``ERR_COMMENT_RESTRICT_WORDS``
     - Comment matched a site ``restricted_words`` pattern
   * - ``20``
     - ``ERR_IMG_NOT_FOUND``
     - Referenced uploaded image does not exist in storage

Public Endpoints
----------------

.. list-table::
   :header-rows: 1
   :widths: 12 36 52

   * - Method
     - Endpoint
     - Description
   * - ``GET``
     - ``/ping`` or ``/api/v1/ping``
     - Health check returning ``pong``.
   * - ``GET``
     - ``/robots.txt``
     - Remark42 crawler allow/disallow directives.
   * - ``GET``
     - ``/api/v1/config?site=<s>``
     - Site configuration payload (auth providers, edit window, size limits, thresholds,
       admins, upload size, flags).
   * - ``GET``
     - ``/api/v1/find``
     - Query comments by ``site``, optional ``url``, ``format=tree|plain``,
       ``sort=-time|+time|-active|+active|-score|+score|-controversy|+controversy``,
       ``limit``, ``offset_id``, ``since=<ms>``, ``view=user``.
   * - ``GET``
     - ``/api/v1/id/<id>?site=<s>&url=<u>``
     - Fetch a single comment by ID (or imported ``external_id``).
   * - ``GET``
     - ``/api/v1/comments?site=<s>&user=<uid>&limit=<n>&skip=<n>``
     - Paginated public comments authored by a user.
   * - ``GET``
     - ``/api/v1/last/<limit>?site=<s>&since=<ms>``
     - Most recent public comments across a site (max 1000).
   * - ``GET``
     - ``/api/v1/count?site=<s>&url=<u>``
     - Comment count for a single post URL.
   * - ``POST``
     - ``/api/v1/counts?site=<s>``
     - Batch comment counts for a JSON array of post URLs.
   * - ``GET``
     - ``/api/v1/list?site=<s>&limit=<n>&skip=<n>``
     - List posts (``PostInfo`` objects) ordered by latest activity.
   * - ``GET``
     - ``/api/v1/info?site=<s>&url=<u>``
     - ``PostInfo`` metadata for a single post URL.
   * - ``GET``
     - ``/api/v1/rss/post?site=<s>&url=<u>``
     - RSS 2.0 feed of recent comments on a post (up to 20 items).
   * - ``GET``
     - ``/api/v1/rss/site?site=<s>``
     - RSS 2.0 feed of recent comments across a site.
   * - ``GET``
     - ``/api/v1/rss/reply?site=<s>&user=<uid>``
     - RSS 2.0 feed of replies to a user over the last 31 days.
   * - ``GET``
     - ``/api/v1/picture/<user_hash>/<image_id>``
     - Serve an uploaded comment image with ETag caching and strict headers.
   * - ``GET``
     - ``/api/v1/img?src=<b64>&sig=<hmac>[&exp=<ts>]``
     - HMAC-signed external image proxy with SSRF validation.
   * - ``GET``
     - ``/avatar/<id>`` or ``/api/v1/avatar/<id>``
     - Deterministic SVG identicon avatar with ETag caching.

Authenticated User Endpoints
----------------------------

Mutating requests authenticated via cookies must include ``X-XSRF-TOKEN`` matching the
``XSRF-TOKEN`` cookie.

.. list-table::
   :header-rows: 1
   :widths: 12 36 52

   * - Method
     - Endpoint
     - Description
   * - ``GET``
     - ``/api/v1/user?site=<s>``
     - Return current authenticated Remark42 user (bridges Django session logins).
   * - ``POST``
     - ``/api/v1/comment``
     - Create a comment (JSON: ``text``, ``locator: {site, url}``, optional ``pid``,
       ``title``). Returns ``201 Created``.
   * - ``PUT``
     - ``/api/v1/comment/<id>?site=<s>&url=<u>``
     - Edit comment text (``{"text": "..."}``) or soft-delete (``{"delete": true}``) within
       ``edit_duration``.
   * - ``POST``
     - ``/api/v1/preview?site=<s>``
     - Render Markdown/LaTeX preview HTML (validates uploaded pictures exist).
   * - ``PUT``
     - ``/api/v1/vote/<id>?site=<s>&url=<u>&vote=1|-1``
     - Upvote, downvote, or toggle/cancel vote.
   * - ``POST``
     - ``/api/v1/picture?site=<s>``
     - Upload an image (multipart ``file`` field; returns ``{"id": "<user_hash>/<image_id>"}``).
   * - ``GET`` / ``DELETE``
     - ``/api/v1/email?site=<s>``
     - Inspect or remove current user's reply email subscription.
   * - ``POST``
     - ``/api/v1/email/subscribe?site=<s>&address=<email>``
     - Request email subscription confirmation token.
   * - ``POST``
     - ``/api/v1/email/confirm?site=<s>&tkn=<token>``
     - Confirm email subscription using signed token.
   * - ``GET``
     - ``/api/v1/userdata?site=<s>``
     - Download GDPR gzipped JSON export of user's own data.
   * - ``POST``
     - ``/api/v1/deleteme?site=<s>``
     - Generate a signed GDPR account-erasure request token/link.

Admin Endpoints
---------------

Require an authenticated admin user (Django staff/superuser or ``PYREMARK42_ADMIN_PASSWD``
Basic Auth):

.. list-table::
   :header-rows: 1
   :widths: 14 36 50

   * - Method
     - Endpoint
     - Description
   * - ``DELETE``
     - ``/api/v1/admin/comment/<id>?site=<s>&url=<u>``
     - Soft-delete a comment (and clean up orphan pictures).
   * - ``PUT``
     - ``/api/v1/admin/pin/<id>?site=<s>&url=<u>&pin=1|0``
     - Pin or unpin a comment.
   * - ``PUT``
     - ``/api/v1/admin/title/<id>?site=<s>&url=<u>``
     - Fetch/update the post title on a comment and page.
   * - ``PUT``
     - ``/api/v1/admin/readonly?site=<s>&url=<u>&ro=1|0``
     - Toggle post read-only state.
   * - ``PUT``
     - ``/api/v1/admin/verify/<uid>?site=<s>&verified=1|0``
     - Mark or unmark a user as verified.
   * - ``GET`` / ``PUT`` / ``DELETE``
     - ``/api/v1/admin/user/<uid>?site=<s>``
     - Inspect user info, block/unblock (``block=1|0&ttl=24h``), or hard-delete all user data.
   * - ``GET``
     - ``/api/v1/admin/blocked?site=<s>``
     - List currently blocked users on the site.
   * - ``GET``
     - ``/api/v1/admin/deleteme?site=<s>&token=<tkn>``
     - Execute a signed GDPR deletion request (``HEAD`` returns ``405``).
   * - ``GET``
     - ``/api/v1/admin/export?site=<s>&mode=file|stream``
     - Export site comments in native Remark42 NDJSON format.
   * - ``POST``
     - ``/api/v1/admin/import`` & ``/api/v1/admin/import/form``
     - Import comments (``provider=native|disqus|wordpress|commento``).
   * - ``POST``
     - ``/api/v1/admin/remap?site=<s>``
     - Apply Remark42 URL remapping rules.
   * - ``GET``
     - ``/api/v1/admin/wait?site=<s>``
     - Check migration completion status.

Authentication & Email Pages
----------------------------

- ``GET /auth/status`` — ``{"status": "logged in" | "not logged in"}``
- ``GET /auth/list?site=<s>`` — enabled auth providers for the site
- ``GET /auth/user?site=<s>`` — auth-layer user payload or ``401``
- ``GET`` / ``POST /auth/logout`` — clear Remark42 cookies and Django session
- ``GET /auth/anonymous/login?user=<name>&aud=<s>`` — anonymous login
- ``GET /auth/email/login`` — request or verify passwordless email login token
- ``GET /auth/<provider>/login?site=<s>&from=<url>`` — dynamic ``django-allauth`` OAuth login
- ``GET /auth/oauth/complete`` — allauth post-login JWT bridge
- ``GET /auth/handoff/start``, ``GET /auth/handoff/done``, ``POST /auth/handoff/status``,
  ``POST /auth/handoff/redeem``, ``POST /auth/handoff/cancel`` — PKCE cross-site handoff
- ``GET`` / ``POST /email/login.html`` — browser email-login confirmation page
- ``GET`` / ``POST /email/subscribe.html`` — browser email-subscription confirmation page
- ``GET`` / ``POST /email/unsubscribe.html`` — one-click email unsubscribe page (``HEAD`` returns ``405``)

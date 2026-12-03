Authentication
==============

PyRemark42 implements Remark42's cookie/JWT authentication contract while delegating OAuth2
social logins to `django-allauth <https://docs.allauth.org/>`_.

Tokens & Cookies
----------------

Successful authentication issues:

- ``JWT``: ``HttpOnly`` HS256-signed JWT cookie (``SameSite=Lax`` by default, or
  ``SameSite=None; Secure; Partitioned`` when ``X-Remark42-Partitioned-Cookie: 1`` is sent
  over HTTPS).
- ``XSRF-TOKEN``: readable cookie whose value must be echoed in the ``X-XSRF-TOKEN`` header
  on mutating requests (``POST``, ``PUT``, ``PATCH``, ``DELETE``).

When ``PYREMARK42_SEND_JWT_HEADER=True`` is enabled, the ``X-JWT`` response header is also
sent and accepted as an alternative to cookies (for environments that block third-party
cookies).

Query-string ``?jwt=...`` tokens are always stripped and rejected by
``Remark42SecurityMiddleware``.

Built-in Auth Methods
---------------------

Anonymous Login
^^^^^^^^^^^^^^^

Enabled per site via ``CommentSite.anonymous_comments_enabled = True``:

.. code-block:: text

   GET /auth/anonymous/login?user=<display_name>&aud=<site_id>

Display names must be 3–64 characters and cannot look like an email address.

Passwordless Email Login
^^^^^^^^^^^^^^^^^^^^^^^^

Two-step flow matching Remark42:

1. Request a login token:

   .. code-block:: text

      GET /auth/email/login?address=alice@example.com&user=Alice&site=remark

   PyRemark42 emails a short-lived one-time confirmation token and link to
   ``/email/login.html?tkn=<token>``.

2. Verify via API or confirmation page:

   - **API**: ``GET /auth/email/login?token=<token>``
   - **Browser page**: ``GET /email/login.html?tkn=<token>`` renders a confirmation form
     (``GET`` and ``HEAD`` never consume the token, preventing email-scanner prefetching);
     submitting ``POST /email/login.html`` redeems the token once and sets ``JWT`` +
     ``XSRF-TOKEN`` cookies.

OAuth2 Providers via ``django-allauth``
---------------------------------------

PyRemark42 resolves social providers dynamically against
``allauth.socialaccount.providers.registry``—there is no hardcoded per-provider OAuth
implementation.

Out of the box, ``pyremark42/settings.py`` enables four providers:

- ``google`` (``GOOGLE_CLIENT_ID``, ``GOOGLE_CLIENT_SECRET``)
- ``github`` (``GITHUB_CLIENT_ID``, ``GITHUB_CLIENT_SECRET``)
- ``discord`` (``DISCORD_CLIENT_ID``, ``DISCORD_CLIENT_SECRET``)
- ``twitter`` (aliased to ``twitter_oauth2``; ``TWITTER_CLIENT_ID``, ``TWITTER_CLIENT_SECRET``)

Adding Any Other ``django-allauth`` Provider
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Any provider supported by ``django-allauth`` (GitLab, Microsoft, Apple, Patreon, Yandex,
OIDC, etc.) works automatically:

1. Add the provider app to ``INSTALLED_APPS`` in ``pyremark42/settings.py``, e.g.:

   .. code-block:: python

      INSTALLED_APPS += [
          "allauth.socialaccount.providers.gitlab",
      ]

2. Configure its credentials either in ``SOCIALACCOUNT_PROVIDERS`` or via **Django Admin ->
   Social applications**.
3. Add the provider's allauth ID (e.g. ``"gitlab"``) to
   ``CommentSite.enabled_oauth_providers``.
4. PyRemark42 automatically exposes ``GET /auth/gitlab/login?site=<site_id>&from=<url>``
   and includes ``"gitlab"`` in ``/api/v1/config`` and ``/auth/list``.

OAuth callback URLs are handled by ``django-allauth`` under ``/accounts/<provider>/login/callback/``.
After allauth finishes login, ``LOGIN_REDIRECT_URL = "/auth/oauth/complete"`` bridges the
Django session user to Remark42 ``JWT`` + ``XSRF-TOKEN`` cookies and redirects back to the
validated ``from`` URL (open redirects to external/disallowed hosts are rejected).

Cross-Site PKCE Handoff
-----------------------

For embedded iframes in browsers that partition third-party storage, PyRemark42 supports
Remark42's PKCE popup handoff:

1. ``GET /auth/handoff/start?provider=<p>&site=<s>&challenge=<S256_challenge>`` creates a
   pending transaction, sets an ``HttpOnly`` browser-binding cookie
   (``__Host-remark42-handoff-*`` on HTTPS), posts the ``txn`` ID to ``window.opener``, and
   redirects into ``/auth/<provider>/login``.
2. ``GET /auth/oauth/complete`` verifies the browser-binding cookie before marking the
   transaction ``done`` (preventing cross-browser handoff fixation) and deletes the binding
   cookie.
3. ``POST /auth/handoff/status`` (with ``{"txn": "...", "verifier": "..."}``) checks state
   using S256 PKCE verification.
4. ``POST /auth/handoff/redeem`` exchanges the verified ``txn`` + ``verifier`` once for
   ``JWT`` + ``XSRF-TOKEN`` cookies (returning ``204 No Content``).
5. ``POST /auth/handoff/cancel`` cancels a pending transaction.

Django Admin Session Bridge
---------------------------

Users logged into Django Admin (``/admin/``) are automatically recognized on the comment
widget: ``GET /api/v1/user`` issues matching Remark42 ``JWT`` and ``XSRF-TOKEN`` cookies
for the authenticated Django user (with ``admin: true`` for staff/superusers).

HTTP Basic Auth for Automation (``ADMIN_PASSWD``)
-------------------------------------------------

When ``PYREMARK42_ADMIN_PASSWD`` is set to a non-empty string, administrative API calls
(such as backups, imports, or scripts) can authenticate with HTTP Basic Auth:

.. code-block:: bash

   curl -u "admin:${PYREMARK42_ADMIN_PASSWD}" \
     "https://comments.example.com/api/v1/admin/blocked?site=remark"

Cross-site browser requests carrying an ``Authorization: Basic`` header are blocked with
``403 Forbidden`` by ``Remark42SecurityMiddleware``.

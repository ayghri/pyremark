Backup, Migration, GDPR & CLI
=============================

PyRemark42 supports full data portability matching Remark42's native backup format,
third-party comment importers, URL remapping, GDPR endpoints, and Django management
commands.

Management Commands
-------------------

``remark42_backup``
^^^^^^^^^^^^^^^^^^^

Export all comments, user metadata (verified/blocked/email subscriptions), and page
read-only state for a site in Remark42 native NDJSON format (version 1):

.. code-block:: bash

   # Gzipped backup (when filename ends with .gz)
   python manage.py remark42_backup --site remark --output backup.json.gz

   # Plain NDJSON backup
   python manage.py remark42_backup --site remark --output backup.json

``remark42_restore``
^^^^^^^^^^^^^^^^^^^^

Import comments into a site (replaces existing comments on that site inside a single
database transaction):

.. code-block:: bash

   # Remark42 native backup (.json or .json.gz)
   python manage.py remark42_restore --site remark --input backup.json.gz --provider native

   # Disqus XML export
   python manage.py remark42_restore --site remark --input disqus.xml --provider disqus

   # WordPress WXR XML export
   python manage.py remark42_restore --site remark --input wordpress.xml --provider wordpress

   # Commento JSON export
   python manage.py remark42_restore --site remark --input commento.json --provider commento

Supported ``--provider`` values: ``native``, ``remark`` (alias for ``native``), ``disqus``,
``wordpress``, ``commento``.

Importer behavior:

- **Native**: restores comments, reply trees, votes, controversy scores, pins, edit history,
  deleted tombstones, user statuses, and page read-only flags. Refuses imports whose site ID
  does not match the target site.
- **Disqus**: skips deleted threads, imports spam/deleted posts as tombstones, and preserves
  original IDs and threading.
- **WordPress WXR**: imports approved reader comments (``""``, ``"comment"``, ``"review"``),
  skips pingbacks/trackbacks/order notes, and formats comment bodies with WordPress's plain
  HTML/autop/autolink behavior (keeping Markdown characters literal and skipping autolinks
  longer than 2000 characters).
- **Commento**: imports nested comments and normalizes anonymous/deleted commenters.

``remark42_remap``
^^^^^^^^^^^^^^^^^^

Remap page URLs for a site using Remark42's exact and longest-prefix wildcard rules:

.. code-block:: bash

   python manage.py remark42_remap --site remark --rules rules.txt

Example ``rules.txt``:

.. code-block:: text

   https://old.example.com/* https://new.example.com/*
   https://old.example.com/blog/legacy-slug https://new.example.com/posts/new-slug

``recalculate_counts``
^^^^^^^^^^^^^^^^^^^^^^

Recompute ``comment_count``, ``first_comment_at``, and ``last_comment_at`` on every
``Page`` using PyRemark42's tree-aware reachability counter:

.. code-block:: bash

   python manage.py recalculate_counts

HTTP Admin Migrator Endpoints
-----------------------------

The same operations are available over HTTP for admin callers (via admin session/JWT or
``PYREMARK42_ADMIN_PASSWD`` Basic Auth):

- ``GET /api/v1/admin/export?site=<site_id>&mode=file|stream`` — download native NDJSON
  backup (gzipped when ``mode=file``).
- ``POST /api/v1/admin/import?site=<site_id>&provider=native|disqus|wordpress|commento`` —
  import backup from request body.
- ``POST /api/v1/admin/import/form?site=<site_id>&provider=...`` — multipart form upload
  import (``file`` field).
- ``POST /api/v1/admin/remap?site=<site_id>`` — apply URL remap rules from request body.
- ``GET /api/v1/admin/wait?site=<site_id>`` — migration readiness/completion check.

GDPR Data Export & Right to Erasure
-----------------------------------

- **Export own data**: ``GET /api/v1/userdata?site=<site_id>`` returns a gzipped JSON
  archive (``<site>-<user_id>-<YYYYMMDD>.json.gz``) containing the authenticated user's
  profile, email subscription, and all authored comments.
- **Request erasure**: ``POST /api/v1/deleteme?site=<site_id>`` generates a signed 90-day
  deletion token and link.
- **Admin approval**: ``GET /api/v1/admin/deleteme?site=<site_id>&token=<token>``
  hard-deletes the user's comments (scrubbing text and identity while preserving reply tree
  structure), removes their ``SiteUserStatus``, deletes their uploaded images, and updates
  affected page counts. ``HEAD`` requests are rejected with ``405 Method Not Allowed``.

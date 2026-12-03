Installation & Deployment
=========================

Requirements
------------

- Python **3.9+**
- Django **5.2+** (tested through Django 6.1)
- A database supported by Django (SQLite out of the box; PostgreSQL recommended for production)

Local Setup
-----------

1. Create a virtual environment and install dependencies:

   .. code-block:: bash

      python -m venv venv
      source venv/bin/activate
      pip install -r requirements.txt

2. Copy ``.env.example`` to ``.env`` and adjust values as needed:

   .. code-block:: bash

      cp .env.example .env

3. Generate migrations for the local apps and initialize the database:

   .. code-block:: bash

      python manage.py makemigrations sites_app pages comments
      python manage.py migrate

   .. note::

      PyRemark42 intentionally does not commit ``*/migrations/`` files to the repository.
      Generate them once for your deployment database before running ``migrate``.

4. Create an admin account and start the server:

   .. code-block:: bash

      python manage.py createsuperuser
      python manage.py runserver

5. Create your first site:

   - Open ``http://localhost:8000/admin/`` and log in with your superuser credentials.
   - Under **Sites App -> Comment Sites**, click **Add Comment Site**.
   - Set **Name**, **Domain** (e.g. ``localhost`` or ``blog.example.com``), and **Site ID**
     (e.g. ``remark``; if left blank, the auto-generated ``api_key`` is used).
   - Add any additional allowed origins to **Allowed domains** (wildcards such as
     ``*.example.com`` are supported).

6. Visit ``http://localhost:8000/`` to verify the built-in demo page.

Production Deployment
---------------------

PyRemark42 ships standard Django WSGI (``pyremark42.wsgi:application``) and ASGI
(``pyremark42.asgi:application``) entrypoints.

Recommended production checklist:

1. **Secrets & debug mode**:

   - Set ``DEBUG=False``.
   - Generate strong, unique values for ``SECRET_KEY``, ``PYREMARK42_JWT_SECRET``, and
     ``COMMENTS_XTD_SALT``.
   - Set ``ALLOWED_HOSTS`` to the public hostname(s) serving PyRemark42.
   - Set ``PYREMARK42_URL`` to the canonical HTTPS origin (e.g. ``https://comments.example.com``).

2. **Database**:

   Configure ``DATABASES`` in ``pyremark42/settings.py`` (or via a local settings override)
   to point at PostgreSQL or MySQL instead of SQLite.

3. **Static & media files**:

   .. code-block:: bash

      python manage.py collectstatic --noinput

   Serve ``STATIC_ROOT`` (``staticfiles/``) and ``MEDIA_ROOT`` (``media/``) through your
   reverse proxy (Nginx, Caddy, etc.) or object storage. Uploaded comment images are
   served through ``/api/v1/picture/<user_hash>/<image_id>`` with strict security headers,
   not directly from ``/media/``.

4. **Reverse proxy & real client IP**:

   Always run behind TLS (HTTPS). When behind a reverse proxy, configure
   ``PYREMARK42_TRUSTED_PROXIES`` with your proxy's CIDR/IP range (for example
   ``127.0.0.1/32,10.0.0.0/8``) so rate limiting, IP-based voting restrictions, and
   audit logs resolve the true client IP while ignoring forged ``X-Forwarded-For`` headers
   from untrusted peers.

5. **Frame ancestors & throttling**:

   - Restrict ``PYREMARK42_ALLOWED_ANCESTORS`` to the host site(s) allowed to embed the
     comment iframe (e.g. ``https://blog.example.com``).
   - Set ``PYREMARK42_ENABLE_THROTTLING=True`` and tune ``PYREMARK42_THROTTLE_*`` rates.
   - Set ``PYREMARK42_EXTERNAL_IMAGE_PROXY=True`` if you want all third-party images inside
     comments rewritten to signed ``/api/v1/img`` proxy URLs.

Example Gunicorn + Nginx Snippet
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

   gunicorn pyremark42.wsgi:application --bind 127.0.0.1:8000 --workers 4

.. code-block:: nginx

   server {
       listen 443 ssl http2;
       server_name comments.example.com;

       location /static/ {
           alias /srv/pyremark42/staticfiles/;
       }

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }

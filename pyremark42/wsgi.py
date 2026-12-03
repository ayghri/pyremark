"""
WSGI config for pyremark42 project.
"""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "pyremark42.settings")

application = get_wsgi_application()

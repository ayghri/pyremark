"""
Django settings for pyremark42 project.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get("SECRET_KEY", "django-insecure-change-this-in-production")

DEBUG = os.environ.get("DEBUG", "True").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if h.strip()
]

# PyRemark42 settings
PYREMARK42_VERSION = "0.2.0"
PYREMARK42_URL = os.environ.get("PYREMARK42_URL", "").rstrip("/")
PYREMARK42_JWT_SECRET = os.environ.get("PYREMARK42_JWT_SECRET") or SECRET_KEY
PYREMARK42_JWT_TTL = int(os.environ.get("PYREMARK42_JWT_TTL", str(60 * 60 * 24 * 7)))  # 7 days
PYREMARK42_SEND_JWT_HEADER = os.environ.get("PYREMARK42_SEND_JWT_HEADER", "False").lower() in (
    "true",
    "1",
    "yes",
)
PYREMARK42_WEB_ROOT = os.environ.get("PYREMARK42_WEB_ROOT", "")
PYREMARK42_REMARK42_ASSETS_DIR = BASE_DIR / "remark42" / "backend" / "app" / "webassets" / "assets"
PYREMARK42_REMARK42_FRONTEND_PUBLIC_DIR = (
    BASE_DIR / "remark42" / "frontend" / "apps" / "remark42" / "public"
)
PYREMARK42_ALLOWED_ANCESTORS = [
    a.strip() for a in os.environ.get("PYREMARK42_ALLOWED_ANCESTORS", "").split(",") if a.strip()
]
PYREMARK42_TRUSTED_PROXIES = [
    p.strip() for p in os.environ.get("PYREMARK42_TRUSTED_PROXIES", "").split(",") if p.strip()
]
PYREMARK42_ADMIN_PASSWD = os.environ.get("PYREMARK42_ADMIN_PASSWD", "")
PYREMARK42_AUTO_FETCH_TITLE = os.environ.get("PYREMARK42_AUTO_FETCH_TITLE", "False").lower() in (
    "true",
    "1",
    "yes",
)
PYREMARK42_DISABLE_SIGNATURE = os.environ.get("PYREMARK42_DISABLE_SIGNATURE", "False").lower() in (
    "true",
    "1",
    "yes",
)
PYREMARK42_EXTERNAL_IMAGE_PROXY = os.environ.get(
    "PYREMARK42_EXTERNAL_IMAGE_PROXY", "False"
).lower() in ("true", "1", "yes")
PYREMARK42_ENABLE_THROTTLING = os.environ.get("PYREMARK42_ENABLE_THROTTLING", "False").lower() in (
    "true",
    "1",
    "yes",
)

# Media files (uploaded comment images & avatars)
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sites",
    # Third-party
    "rest_framework",
    "corsheaders",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    "allauth.socialaccount.providers.github",
    "allauth.socialaccount.providers.discord",
    "allauth.socialaccount.providers.twitter_oauth2",
    "django_comments_xtd",
    "django_comments",
    # Local apps
    "sites_app",
    "pages",
    "comments",
    "authentication",
    "widget",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "pyremark42.middleware.Remark42SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
]

ROOT_URLCONF = "pyremark42.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "pyremark42.wsgi.application"
ASGI_APPLICATION = "pyremark42.asgi.application"

# Database
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Static files
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Sites framework
SITE_ID = 1

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "authentication.drf_auth.Remark42JWTAuthentication",
        "authentication.drf_auth.Remark42AdminBasicAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.AllowAny",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
    "PAGE_SIZE": 50,
    # Remark42 uses ?format=tree|plain on /api/v1/find; disable DRF's format query override
    "URL_FORMAT_OVERRIDE": None,
    "DEFAULT_THROTTLE_RATES": {
        "remark42_open": os.environ.get("PYREMARK42_THROTTLE_OPEN", "600/min"),
        "remark42_update": os.environ.get("PYREMARK42_THROTTLE_UPDATE", "60/min"),
        "remark42_auth": os.environ.get("PYREMARK42_THROTTLE_AUTH", "120/min"),
        "remark42_admin": os.environ.get("PYREMARK42_THROTTLE_ADMIN", "600/min"),
    },
}

# CORS settings (matching Remark42 CORS headers)
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_ALL_ORIGINS = os.environ.get("CORS_ALLOW_ALL_ORIGINS", "True").lower() in (
    "true",
    "1",
    "yes",
)
CORS_ALLOWED_ORIGINS = [
    "http://localhost:8080",
    "http://127.0.0.1:8080",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "x-api-key",
    "x-csrftoken",
    "x-xsrf-token",
    "x-jwt",
    "x-remark42-partitioned-cookie",
    "x-requested-with",
]
CORS_EXPOSE_HEADERS = [
    "authorization",
    "x-jwt",
]

# django-allauth settings
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]

# After OAuth the popup lands here, which sets Remark42 JWT/XSRF cookies and closes/redirects
LOGIN_REDIRECT_URL = "/auth/oauth/complete"
SOCIALACCOUNT_LOGIN_ON_GET = True

ACCOUNT_LOGIN_BY_CODE_ENABLED = True
ACCOUNT_LOGIN_BY_CODE_TIMEOUT = 300
ACCOUNT_LOGIN_BY_CODE_MAX_ATTEMPTS = 3
ACCOUNT_LOGIN_METHODS = {"email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*", "password2*"]
ACCOUNT_EMAIL_VERIFICATION = "optional"

SOCIALACCOUNT_EMAIL_VERIFICATION = "none"
SOCIALACCOUNT_EMAIL_REQUIRED = False
SOCIALACCOUNT_AUTO_SIGNUP = True

SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online"},
        "APP": {
            "client_id": os.environ.get("GOOGLE_CLIENT_ID", ""),
            "secret": os.environ.get("GOOGLE_CLIENT_SECRET", ""),
        },
    },
    "github": {
        "SCOPE": ["user:email"],
        "APP": {
            "client_id": os.environ.get("GITHUB_CLIENT_ID", ""),
            "secret": os.environ.get("GITHUB_CLIENT_SECRET", ""),
        },
    },
    "discord": {
        "SCOPE": ["identify", "email"],
        "APP": {
            "client_id": os.environ.get("DISCORD_CLIENT_ID", ""),
            "secret": os.environ.get("DISCORD_CLIENT_SECRET", ""),
        },
    },
    "twitter_oauth2": {
        "SCOPE": ["users.read", "tweet.read"],
        "APP": {
            "client_id": os.environ.get("TWITTER_CLIENT_ID", ""),
            "secret": os.environ.get("TWITTER_CLIENT_SECRET", ""),
        },
    },
}

# django-comments-xtd settings
COMMENTS_APP = "django_comments_xtd"
COMMENTS_XTD_MODEL = "comments.models.PyRemark42Comment"
COMMENTS_XTD_MAX_THREAD_LEVEL = 500
COMMENTS_XTD_CONFIRM_EMAIL = True
COMMENTS_XTD_SALT = os.environ.get("COMMENTS_XTD_SALT", "pyremark42-comments-salt")

# Email settings
EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True").lower() in ("true", "1", "yes")
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@localhost")

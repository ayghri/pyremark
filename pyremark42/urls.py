"""
URL configuration for pyremark42 project.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from comments.api.email_pages import (
    EmailLoginPageView,
    EmailSubscribePageView,
    EmailUnsubscribePageView,
)
from comments.api.media_views import AvatarView
from comments.api.views import PingView, RobotsTxtView
from widget.views import DemoView, FaviconView

urlpatterns = [
    path("", DemoView.as_view(), name="demo"),
    path("favicon.ico", FaviconView.as_view(), name="favicon"),
    path("ping", PingView.as_view(), name="ping"),
    path("robots.txt", RobotsTxtView.as_view(), name="robots-txt"),
    path("avatar/<str:avatar_id>", AvatarView.as_view(), name="remark42-legacy-avatar"),
    path(
        "email/unsubscribe.html",
        EmailUnsubscribePageView.as_view(),
        name="remark42-email-unsubscribe-page",
    ),
    path(
        "email/subscribe.html",
        EmailSubscribePageView.as_view(),
        name="remark42-email-subscribe-page",
    ),
    path(
        "email/login.html",
        EmailLoginPageView.as_view(),
        name="remark42-email-login-page",
    ),
    path("web", RedirectView.as_view(url="/web/", permanent=True), name="web-redirect"),
    path("web/", include("widget.urls")),
    path("admin/", admin.site.urls),
    path("api/v1/", include("comments.api.urls")),
    path("auth/", include("authentication.urls")),
    path("accounts/", include("allauth.urls")),
    path("comments/", include("django_comments_xtd.urls")),
]

# Serve static & media files in development
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

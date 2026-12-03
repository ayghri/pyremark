from django.urls import path

from . import views

urlpatterns = [
    path("", views.WebAssetView.as_view(), {"filename": "index.html"}, name="web-index"),
    path("iframe.html", views.WebAssetView.as_view(), {"filename": "iframe.html"}, name="iframe"),
    path("<path:filename>", views.WebAssetView.as_view(), name="web-asset"),
]

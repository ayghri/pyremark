from django.urls import path

from . import views

urlpatterns = [
    path("status", views.AuthStatusView.as_view(), name="auth-status"),
    path("list", views.AuthListView.as_view(), name="auth-list"),
    path("user", views.AuthUserView.as_view(), name="auth-user"),
    path("logout", views.AuthLogoutView.as_view(), name="auth-logout"),
    path("anonymous/login", views.AnonymousLoginView.as_view(), name="auth-anonymous-login"),
    path("email/login", views.EmailLoginView.as_view(), name="auth-email-login"),
    path("oauth/complete", views.OAuthCompleteView.as_view(), name="auth-oauth-complete"),
    path("handoff/start", views.HandoffStartView.as_view(), name="auth-handoff-start"),
    path("handoff/done", views.HandoffDoneView.as_view(), name="auth-handoff-done"),
    path("handoff/status", views.HandoffStatusView.as_view(), name="auth-handoff-status"),
    path("handoff/redeem", views.HandoffRedeemView.as_view(), name="auth-handoff-redeem"),
    path("handoff/cancel", views.HandoffCancelView.as_view(), name="auth-handoff-cancel"),
    path("<str:provider>/login", views.OAuthLoginView.as_view(), name="auth-oauth-login"),
]

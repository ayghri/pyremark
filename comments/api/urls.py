from django.urls import path

from . import gdpr_views, media_views, migrator_views, rss_views, views

urlpatterns = [
    # Public Remark42 REST API
    path("ping", views.PingView.as_view(), name="remark42-api-ping"),
    path("config", views.ConfigView.as_view(), name="remark42-config"),
    path("find", views.FindCommentsView.as_view(), name="remark42-find"),
    path("id/<str:comment_id>", views.CommentByIDView.as_view(), name="remark42-comment-by-id"),
    path("comments", views.UserCommentsView.as_view(), name="remark42-user-comments"),
    path("last/<int:limit>", views.LastCommentsView.as_view(), name="remark42-last-comments"),
    path("count", views.CountView.as_view(), name="remark42-count"),
    path("counts", views.CountsView.as_view(), name="remark42-counts"),
    path("list", views.ListPostsView.as_view(), name="remark42-list"),
    path("info", views.PostInfoView.as_view(), name="remark42-info"),
    # RSS feeds
    path("rss/post", rss_views.RSSPostView.as_view(), name="remark42-rss-post"),
    path("rss/site", rss_views.RSSSiteView.as_view(), name="remark42-rss-site"),
    path("rss/reply", rss_views.RSSRepliesView.as_view(), name="remark42-rss-reply"),
    # Images, proxy, and avatars
    path("picture", media_views.PictureUploadView.as_view(), name="remark42-picture-upload"),
    path(
        "picture/<str:user_hash>/<str:image_id>",
        media_views.PictureServeView.as_view(),
        name="remark42-picture-serve",
    ),
    path("img", media_views.ImageProxyView.as_view(), name="remark42-image-proxy"),
    path("avatar/<str:avatar_id>", media_views.AvatarView.as_view(), name="remark42-api-avatar"),
    # Protected Remark42 REST API
    path("user", views.UserInfoView.as_view(), name="remark42-user"),
    path("userdata", gdpr_views.UserDataExportView.as_view(), name="remark42-userdata"),
    path("deleteme", gdpr_views.DeleteMeRequestView.as_view(), name="remark42-deleteme"),
    path("comment", views.CreateCommentView.as_view(), name="remark42-create-comment"),
    path(
        "comment/<str:comment_id>",
        views.UpdateCommentView.as_view(),
        name="remark42-update-comment",
    ),
    path("preview", views.PreviewCommentView.as_view(), name="remark42-preview"),
    path("vote/<str:comment_id>", views.VoteView.as_view(), name="remark42-vote"),
    # Email subscriptions
    path("email", views.EmailSubscriptionView.as_view(), name="remark42-email"),
    path("email/subscribe", views.EmailSubscribeView.as_view(), name="remark42-email-subscribe"),
    path("email/confirm", views.EmailConfirmView.as_view(), name="remark42-email-confirm"),
    # Admin Remark42 REST API
    path(
        "admin/comment/<str:comment_id>",
        views.AdminDeleteCommentView.as_view(),
        name="remark42-admin-delete",
    ),
    path(
        "admin/pin/<str:comment_id>",
        views.AdminPinCommentView.as_view(),
        name="remark42-admin-pin",
    ),
    path(
        "admin/title/<str:comment_id>",
        gdpr_views.AdminSetTitleView.as_view(),
        name="remark42-admin-title",
    ),
    path("admin/readonly", views.AdminReadOnlyView.as_view(), name="remark42-admin-readonly"),
    path(
        "admin/verify/<str:user_id>",
        views.AdminVerifyUserView.as_view(),
        name="remark42-admin-verify",
    ),
    path(
        "admin/user/<str:user_id>",
        gdpr_views.AdminUserView.as_view(),
        name="remark42-admin-user",
    ),
    path("admin/blocked", views.AdminBlockedUsersView.as_view(), name="remark42-admin-blocked"),
    path("admin/deleteme", gdpr_views.AdminDeleteMeView.as_view(), name="remark42-admin-deleteme"),
    # Admin Migrator API (export, import, remap, wait)
    path("admin/export", migrator_views.AdminExportView.as_view(), name="remark42-admin-export"),
    path("admin/import", migrator_views.AdminImportView.as_view(), name="remark42-admin-import"),
    path(
        "admin/import/form",
        migrator_views.AdminImportFormView.as_view(),
        name="remark42-admin-import-form",
    ),
    path("admin/remap", migrator_views.AdminRemapView.as_view(), name="remark42-admin-remap"),
    path("admin/wait", migrator_views.AdminWaitView.as_view(), name="remark42-admin-wait"),
]

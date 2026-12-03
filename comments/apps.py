from django.apps import AppConfig


class CommentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "comments"
    verbose_name = "Comments"

    def ready(self):
        from django_comments.signals import comment_was_posted

        from comments.handlers import on_comment_posted

        comment_was_posted.connect(on_comment_posted)

from django import template
from django.db.models import Q

from comments.models import PyRemark42Comment

register = template.Library()


@register.filter
def is_owner(comment, request):
    """Check if request user owns the comment."""
    if request.user.is_authenticated:
        return comment.user_id == request.user.id or request.user.is_staff
    elif request.session.session_key:
        return comment.anonymous_session_key == request.session.session_key
    return False


@register.filter
def get_replies(comment, request):
    """Get visible replies for a comment."""
    base_query = Q(
        page=comment.page,
        parent_id=comment.id,
        is_removed=False,
        is_deleted=False,
    )

    if request.user.is_authenticated:
        visibility_query = Q(is_public=True) | Q(user=request.user)
    else:
        session_key = request.session.session_key or ""
        visibility_query = Q(is_public=True) | Q(anonymous_session_key=session_key)

    return (
        PyRemark42Comment.objects.filter(base_query & visibility_query)
        .exclude(id=comment.id)
        .order_by("submit_date")
    )

"""Pytest configuration and fixtures for PyRemark42 tests."""

import pytest
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from rest_framework.test import APIClient

from authentication.tokens import Remark42User, encode_id, issue_auth_tokens
from comments.models import PyRemark42Comment
from pages.models import Page
from sites_app.models import CommentSite


@pytest.fixture
def user(db):
    """Create a regular Django user."""
    return User.objects.create_user(
        username="testuser",
        email="test@example.com",
        password="testpass123",
        first_name="Test",
        last_name="User",
    )


@pytest.fixture
def admin_user(db):
    """Create a Django superuser."""
    return User.objects.create_superuser(
        username="admin",
        email="admin@example.com",
        password="adminpass123",
    )


@pytest.fixture
def another_user(db):
    """Create another regular Django user."""
    return User.objects.create_user(
        username="anotheruser",
        email="another@example.com",
        password="testpass123",
    )


@pytest.fixture
def comment_site(db):
    """Create a default Remark42-configured CommentSite."""
    return CommentSite.objects.create(
        name="Test Site",
        site_id="remark",
        domain="example.com",
        allowed_domains=["example.com", "*.example.com", "localhost"],
        anonymous_comments_enabled=True,
        moderation_enabled=False,
        enabled_oauth_providers=["google", "github"],
        max_thread_level=500,
        edit_duration=300,
    )


@pytest.fixture
def comment_site_moderated(db):
    """Create a moderated CommentSite."""
    return CommentSite.objects.create(
        name="Moderated Site",
        site_id="moderated",
        domain="moderated.com",
        allowed_domains=["moderated.com"],
        anonymous_comments_enabled=True,
        moderation_enabled=True,
        auto_approve_authenticated=True,
    )


@pytest.fixture
def comment_site_no_anonymous(db):
    """Create a CommentSite that disallows anonymous comments."""
    return CommentSite.objects.create(
        name="No Anonymous Site",
        site_id="noanon",
        domain="noanon.com",
        allowed_domains=["noanon.com"],
        anonymous_comments_enabled=False,
    )


@pytest.fixture
def page(db, comment_site):
    """Create a test Page with comments enabled."""
    return Page.objects.create(
        site=comment_site,
        url="https://example.com/test-article",
        title="Test Article",
        comments_enabled=True,
    )


@pytest.fixture
def page_closed(db, comment_site):
    """Create a read-only / closed Page."""
    return Page.objects.create(
        site=comment_site,
        url="https://example.com/closed-article",
        title="Closed Article",
        comments_enabled=False,
        read_only=True,
    )


@pytest.fixture
def comment(db, page, user):
    """Create a top-level test comment."""
    author_id = f"email_{encode_id(user.email.lower())}"
    c = PyRemark42Comment.objects.create(
        page=page,
        comment="<p>This is a test comment</p>",
        orig="This is a test comment",
        post_title=page.title,
        user=user,
        author_id=author_id,
        user_name=user.get_full_name() or user.username,
        user_email=user.email,
        content_type=ContentType.objects.get_for_model(Page),
        object_pk=str(page.pk),
        site_id=1,
        is_public=True,
        level=0,
        parent_id=0,
    )
    page.update_comment_count()
    return c


@pytest.fixture
def anonymous_comment(db, page):
    """Create an anonymous comment."""
    c = PyRemark42Comment.objects.create(
        page=page,
        comment="<p>This is an anonymous comment</p>",
        orig="This is an anonymous comment",
        post_title=page.title,
        user=None,
        author_id="anonymous_test123",
        user_name="Anon",
        anonymous_name="Anon",
        anonymous_session_key="test-session-key-12345",
        content_type=ContentType.objects.get_for_model(Page),
        object_pk=str(page.pk),
        site_id=1,
        is_public=True,
        level=0,
        parent_id=0,
    )
    page.update_comment_count()
    return c


@pytest.fixture
def reply_comment(db, page, comment, another_user):
    """Create a level-1 reply to `comment`."""
    author_id = f"email_{encode_id(another_user.email.lower())}"
    c = PyRemark42Comment.objects.create(
        page=page,
        comment="<p>This is a reply</p>",
        orig="This is a reply",
        post_title=page.title,
        user=another_user,
        author_id=author_id,
        user_name=another_user.username,
        user_email=another_user.email,
        parent_id=comment.id,
        content_type=ContentType.objects.get_for_model(Page),
        object_pk=str(page.pk),
        site_id=1,
        is_public=True,
        level=1,
    )
    page.update_comment_count()
    return c


@pytest.fixture
def api_client():
    """Unauthenticated APIClient."""
    return APIClient()


def make_jwt_client(
    *,
    user_id: str,
    name: str,
    site_id: str = "remark",
    admin: bool = False,
    email: str = "",
    django_user=None,
) -> tuple[APIClient, str, str]:
    """Build an APIClient carrying Remark42 JWT + XSRF cookies and X-XSRF-TOKEN header."""
    client = APIClient()
    principal = Remark42User(
        id=user_id,
        name=name,
        admin=admin,
        site_id=site_id,
        email=email,
        django_user=django_user,
    )
    jwt_token, xsrf_token = issue_auth_tokens(principal)
    client.cookies["JWT"] = jwt_token
    client.cookies["XSRF-TOKEN"] = xsrf_token
    client.credentials(HTTP_X_XSRF_TOKEN=xsrf_token)
    return client, jwt_token, xsrf_token


@pytest.fixture
def authenticated_api_client(user, comment_site):
    """APIClient authenticated via Remark42 JWT + XSRF as `user`."""
    uid = f"email_{encode_id(user.email.lower())}"
    client, _, _ = make_jwt_client(
        user_id=uid,
        name=user.get_full_name() or user.username,
        site_id=comment_site.effective_site_id,
        email=user.email,
        django_user=user,
    )
    return client


@pytest.fixture
def another_api_client(another_user, comment_site):
    """APIClient authenticated via Remark42 JWT + XSRF as `another_user`."""
    uid = f"email_{encode_id(another_user.email.lower())}"
    client, _, _ = make_jwt_client(
        user_id=uid,
        name=another_user.username,
        site_id=comment_site.effective_site_id,
        email=another_user.email,
        django_user=another_user,
    )
    return client


@pytest.fixture
def admin_api_client(admin_user, comment_site):
    """APIClient authenticated via Remark42 JWT + XSRF as `admin_user`."""
    uid = f"admin_{admin_user.pk}"
    client, _, _ = make_jwt_client(
        user_id=uid,
        name=admin_user.username,
        site_id=comment_site.effective_site_id,
        admin=True,
        email=admin_user.email,
        django_user=admin_user,
    )
    return client


@pytest.fixture
def anon_api_client(comment_site):
    """APIClient authenticated as an anonymous Remark42 user."""
    client, _, _ = make_jwt_client(
        user_id="anonymous_visitor1",
        name="Anon Visitor",
        site_id=comment_site.effective_site_id,
    )
    return client

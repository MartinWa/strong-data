"""Every state-changing view rejects a POST that carries no CSRF token."""

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

POST_ROUTES = (
    ("delete_sessions", {}),
    ("delete_session", {"pk": 1}),
    ("undo_delete", {}),
    ("delete_group", {}),
    ("revoke_token", {"pk": 1}),
    ("delete_token", {"pk": 1}),
    ("muscles", {}),
    ("tokens", {}),
    ("imports", {}),
    ("preview", {}),
)


@pytest.fixture
def signed_in(db):
    user = get_user_model().objects.create_user("csrf-user", password="x")
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    return client


@pytest.mark.parametrize(("route", "kwargs"), POST_ROUTES)
def test_state_changing_view_rejects_a_missing_csrf_token(signed_in, route, kwargs):
    response = signed_in.post(reverse(route, kwargs=kwargs), {})

    assert response.status_code == 403


def test_csrf_middleware_is_installed():
    assert "django.middleware.csrf.CsrfViewMiddleware" in settings.MIDDLEWARE

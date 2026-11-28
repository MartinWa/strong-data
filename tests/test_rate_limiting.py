"""Login rate limiting locks one username and connection address pair at a time."""

from datetime import timedelta

import pytest
from axes.models import AccessAttempt
from axes.utils import reset
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse

USERNAME = "lockout-target"
OTHER_USERNAME = "second-account"
PASSWORD = "synthetic-password-1"
WRONG_PASSWORD = "synthetic-wrong-password"

CLIENT_ADDRESS = "203.0.113.7"
OTHER_ADDRESS = "198.51.100.4"

FAILURE_LIMIT = 3
LOCKOUT_STATUS = 429
LOGIN_ROUTES = ("login", "admin:login")


@pytest.fixture(autouse=True)
def clear_attempts(db):
    reset()
    yield
    reset()


@pytest.fixture
def account(db):
    user = get_user_model().objects.create_user(USERNAME, password=PASSWORD, is_staff=True)
    get_user_model().objects.create_user(OTHER_USERNAME, password=PASSWORD, is_staff=True)
    return user


def login(client, route, username, password, address=CLIENT_ADDRESS):
    return client.post(
        reverse(route),
        {"username": username, "password": password},
        REMOTE_ADDR=address,
    )


@pytest.mark.parametrize("route", LOGIN_ROUTES)
@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=FAILURE_LIMIT)
def test_repeated_wrong_passwords_lock_the_pair(account, client, route):
    for _ in range(FAILURE_LIMIT - 1):
        assert login(client, route, USERNAME, WRONG_PASSWORD).status_code == 200

    locked = login(client, route, USERNAME, WRONG_PASSWORD)
    refused = login(client, route, USERNAME, PASSWORD)

    assert locked.status_code == LOCKOUT_STATUS
    assert refused.status_code == LOCKOUT_STATUS


@pytest.mark.parametrize("route", LOGIN_ROUTES)
@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=FAILURE_LIMIT)
def test_the_correct_password_still_works_before_any_failure(account, client, route):
    assert login(client, route, USERNAME, PASSWORD).status_code == 302


@pytest.mark.parametrize("route", LOGIN_ROUTES)
@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=FAILURE_LIMIT)
def test_another_username_from_the_lockout_address_is_not_locked(account, client, route):
    for _ in range(FAILURE_LIMIT):
        login(client, route, USERNAME, WRONG_PASSWORD)
    assert login(client, route, USERNAME, PASSWORD).status_code == LOCKOUT_STATUS

    assert login(client, route, OTHER_USERNAME, PASSWORD).status_code == 302


@pytest.mark.parametrize("route", LOGIN_ROUTES)
@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=FAILURE_LIMIT)
def test_the_same_username_from_another_address_is_not_locked(account, client, route):
    for _ in range(FAILURE_LIMIT):
        login(client, route, USERNAME, WRONG_PASSWORD, address=OTHER_ADDRESS)
    assert login(client, route, USERNAME, PASSWORD, address=OTHER_ADDRESS).status_code == (
        LOCKOUT_STATUS
    )

    assert login(client, route, USERNAME, PASSWORD, address=CLIENT_ADDRESS).status_code == 302


@override_settings(AXES_ENABLED=True, AXES_FAILURE_LIMIT=FAILURE_LIMIT)
def test_a_blocked_retry_does_not_extend_the_lockout(account, client):
    for _ in range(FAILURE_LIMIT):
        login(client, "login", USERNAME, WRONG_PASSWORD)

    attempt = AccessAttempt.objects.get(username=USERNAME, ip_address=CLIENT_ADDRESS)
    expires_at = attempt.attempt_time + timedelta(hours=1)
    failures = attempt.failures_since_start

    assert login(client, "login", USERNAME, WRONG_PASSWORD).status_code == LOCKOUT_STATUS

    attempt.refresh_from_db()
    assert attempt.attempt_time + timedelta(hours=1) == expires_at
    assert attempt.failures_since_start == failures

import re
from decimal import Decimal

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import translation

from strong_data.views import server_error
from workouts.limits import MAX_UPLOAD_BYTES
from workouts.models import ApiToken
from workouts.reports import _tick_label
from workouts.services import import_workouts_csv
from workouts.templatetags.formatting import num

SWEDISH = "sv"
ENGLISH = "en"
HTML_LANG = re.compile(r'<html\b[^>]*\blang="([^"]+)"')
NUMERIC_ATTRIBUTE = re.compile(r'\b(?:x|y|x1|y1|x2|y2|cx|cy|width|height)="(-?[0-9.,]+)"')
CSV = (
    "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
    "2026-01-05 09:00:00,Push Day #1,54m,Bench Press (Barbell),1,80,5,0,0,8.0\n"
    "2026-01-05 09:05:00,Push Day #1,54m,Chest Fly,1,,,0,0,\n"
)


def with_language(client, language):
    client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
    return client


def html_language(response) -> str:
    return HTML_LANG.search(response.content.decode()).group(1)


@pytest.fixture(autouse=True)
def pending_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("STRONG_PENDING_DIR", str(tmp_path / "pending"))


@pytest.fixture
def reader(db):
    user = get_user_model().objects.create_user(username="swedish-reader", password="synthetic-x")
    import_workouts_csv(user, CSV)
    return user


def signed_in(client, user):
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_a_first_visit_is_english_even_when_the_browser_asks_for_swedish(client):
    response = client.get(reverse("login"), headers={"accept-language": "sv-SE,sv;q=0.9"})

    assert html_language(response) == ENGLISH
    assert response["Content-Language"] == ENGLISH
    assert "Remember me" in response.content.decode()
    assert "Kom ihåg mig" not in response.content.decode()


@pytest.mark.django_db
def test_an_unsupported_cookie_falls_back_to_english(client):
    response = with_language(client, "de").get(reverse("login"))

    assert html_language(response) == ENGLISH
    assert response["Content-Language"] == ENGLISH
    assert "Remember me" in response.content.decode()


@pytest.mark.django_db
def test_a_supported_cookie_renders_swedish(client):
    response = with_language(client, SWEDISH).get(reverse("login"))

    assert html_language(response) == SWEDISH
    assert response["Content-Language"] == SWEDISH
    assert "Kom ihåg mig" in response.content.decode()


@pytest.mark.django_db
def test_a_language_dependent_page_varies_on_the_cookie(client):
    response = client.get(reverse("login"))

    assert "Cookie" in response.headers["Vary"].split(", ")


@pytest.mark.django_db
@override_settings(LANGUAGE_COOKIE_SECURE=True)
def test_posting_a_language_sets_a_private_cookie_and_keeps_the_whole_return_url(client, reader):
    signed_in(client, reader)
    target = f"{reverse('sessions')}?q=push&page=2&from=2026-01-01"

    for language, expected in ((SWEDISH, "sv"), (ENGLISH, "en")):
        response = client.post(reverse("set_language"), {"language": language, "next": target})
        cookie = response.cookies[settings.LANGUAGE_COOKIE_NAME]

        assert response.status_code == 302
        assert response["Location"] == target
        assert cookie.value == expected
        assert cookie["httponly"] is True
        assert cookie["samesite"] == "Lax"
        assert cookie["secure"] is True
        assert cookie["max-age"] == ""


@pytest.mark.django_db
def test_a_get_to_the_language_route_changes_nothing(client):
    response = with_language(client, SWEDISH).get(
        reverse("set_language"), {"language": ENGLISH, "next": reverse("sessions")}
    )

    assert response.status_code == 302
    assert settings.LANGUAGE_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
def test_a_cookie_for_a_language_the_site_does_not_offer_still_renders_english(client):
    response = client.post(reverse("set_language"), {"language": "de", "next": reverse("login")})

    assert response.status_code == 302
    assert html_language(client.get(reverse("login"))) == ENGLISH


@pytest.mark.django_db
def test_an_external_return_url_is_replaced_by_the_site_root(client):
    response = client.post(
        reverse("set_language"), {"language": SWEDISH, "next": "https://example.invalid/steal"}
    )

    assert response["Location"] == "/"
    assert response.cookies[settings.LANGUAGE_COOKIE_NAME].value == SWEDISH


@pytest.mark.django_db
def test_the_admin_stays_english_behind_a_swedish_cookie(client):
    keeper = get_user_model().objects.create_superuser(username="admin-keeper", password="x")
    signed_in(client, keeper)
    response = with_language(client, SWEDISH).get(reverse("admin:index"))

    assert html_language(response) == ENGLISH
    assert response["Content-Language"] == ENGLISH


@pytest.mark.django_db
def test_the_json_api_stays_english_and_uncached_behind_a_swedish_cookie(client):
    response = with_language(client, SWEDISH).get("/api/v1/summary")

    assert response.status_code == 401
    assert response["Content-Language"] == ENGLISH
    assert response["Cache-Control"] == "no-store"
    assert "Cookie" not in response.headers.get("Vary", "")


@pytest.mark.django_db
def test_the_generated_reference_stays_english_behind_a_swedish_cookie(client, reader):
    signed_in(client, reader)
    english = client.get("/api/v1/docs")
    swedish = with_language(client, SWEDISH).get("/api/v1/docs")

    assert swedish.status_code == 200
    assert swedish["Content-Language"] == ENGLISH
    assert swedish.content == english.content


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/api/v1", "/admin"])
def test_the_prefixes_without_their_trailing_slash_are_english_only_too(client, path):
    assert with_language(client, SWEDISH).get(path)["Content-Language"] == ENGLISH


@pytest.mark.django_db
def test_a_swedish_page_translates_the_shell_and_the_page_copy(client, reader):
    body = (
        with_language(signed_in(client, reader), SWEDISH).get(reverse("sessions")).content.decode()
    )

    assert "Pass</a>" in body
    assert "Rapporter" in body
    assert "Logga ut" in body
    assert '<span class="visually-hidden">Konto</span>' in body
    assert "Log out" not in body


@pytest.mark.django_db
def test_the_account_menu_offers_each_language_in_its_own_name(client, reader):
    body = (
        with_language(signed_in(client, reader), SWEDISH).get(reverse("sessions")).content.decode()
    )
    menu = re.search(r'<div id="account-menu".*?</div>', body, re.S).group(0)

    assert '<option value="en" lang="en">English</option>' in menu
    assert '<option value="sv" lang="sv" selected>Svenska</option>' in menu
    assert 'name="next" value="/sessions/"' in menu
    assert menu.count('name="csrfmiddlewaretoken"') == 2


@pytest.mark.django_db
def test_the_one_time_token_secret_omits_the_language_selector_until_the_next_visit(client, reader):
    signed_in(with_language(client, SWEDISH), reader)

    created = client.post(reverse("tokens"), {"name": "laptop"})
    revealed = created.content.decode()

    assert "Hemlighet" in revealed
    assert reverse("set_language") not in revealed
    assert "language-select" not in revealed
    assert reverse("set_language") in client.get(reverse("tokens")).content.decode()


def test_numbers_follow_the_configured_language():
    with translation.override(SWEDISH):
        assert num(Decimal("1234.5")) == "1\u00a0234,5"
        assert num(Decimal("72.4"), 1) == "72,4"
        assert num(Decimal("0.005"), 2) == "0,01"
        assert num(Decimal("100")) == "100"
        assert _tick_label(72.80000000000001, " kg") == "72,8 kg"
    with translation.override(ENGLISH):
        assert num(Decimal("1234.5")) == "1,234.5"
        assert _tick_label(72.80000000000001, " kg") == "72.8 kg"
        assert _tick_label(10.0, "t") == "10t"


@pytest.mark.django_db
def test_swedish_chart_geometry_keeps_decimal_points(client, reader):
    body = (
        with_language(signed_in(client, reader), SWEDISH)
        .get(reverse("report_time"), {"range": "all"})
        .content.decode()
    )

    assert '<svg class="chart' in body
    for value in NUMERIC_ATTRIBUTE.findall(body):
        assert "," not in value, value


@pytest.mark.django_db
def test_the_upload_limit_attribute_stays_machine_readable_in_swedish(client, reader):
    body = (
        with_language(signed_in(client, reader), SWEDISH).get(reverse("imports")).content.decode()
    )

    assert f'data-max-bytes="{MAX_UPLOAD_BYTES}"' in body


@pytest.mark.django_db
def test_a_swedish_flash_message_and_form_copy(client, reader):
    token, _secret = ApiToken.generate(owner=reader, name="kettlebell", expires_at=None)

    revoked = with_language(signed_in(client, reader), SWEDISH).post(
        reverse("revoke_token", args=[token.pk]), follow=True
    )

    body = revoked.content.decode()
    assert "Återkallade kettlebell. Klienter som använder den slutar fungera nu." in body
    assert "Dina token" in body


@pytest.mark.django_db
def test_the_error_pages_are_translated(client):
    missing = with_language(client, SWEDISH).get("/nowhere/")

    assert missing.status_code == 404
    assert "Sidan hittades inte" in missing.content.decode()


def test_the_server_error_page_is_translated():
    with translation.override(SWEDISH):
        body = server_error(RequestFactory().get("/boom/")).content.decode()

    assert "Något gick fel" in body
    assert "Försök igen eller logga in för att fortsätta." in body


@pytest.mark.django_db
def test_the_swedish_imports_page_translates_the_form_and_the_parser_error(client, reader):
    page = (
        with_language(signed_in(client, reader), SWEDISH).get(reverse("imports")).content.decode()
    )

    assert "Importera en Strong CSV-export" in page
    assert "Dra en CSV-export hit" in page

    refused = (
        with_language(signed_in(client, reader), SWEDISH)
        .post(
            reverse("imports"),
            {"csv_file": SimpleUploadedFile("export.csv", b"Date,Workout Name\n2026-01-05,Push\n")},
        )
        .content.decode()
    )

    assert "Obligatoriska CSV-rubriker saknas:" in refused


WARNING_CSV = (
    "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
    "2026-10-02 18:00:00,Synth Push,55m,Bench Press (Barbell),1,80,5,0,0,8.0\n"
    "2026-10-02 18:09:00,Synth Push,55m,Chest Fly,1,heavy,10,0,0,7.0\n"
)


@pytest.mark.django_db
def test_a_staged_preview_translates_its_warning_causes_when_the_language_changes(client, reader):
    signed_in(client, reader)
    upload = client.post(
        reverse("imports"),
        {
            "csv_file": SimpleUploadedFile(
                "export.csv", WARNING_CSV.encode(), content_type="text/csv"
            )
        },
    )
    assert upload.status_code == 302
    assert upload["Location"] == reverse("preview")

    swedish = with_language(client, SWEDISH).get(reverse("preview")).content.decode()
    assert "ogiltig vikt; sparas som tomt" in swedish
    assert "invalid weight; stored as null" not in swedish

    english = with_language(client, ENGLISH).get(reverse("preview")).content.decode()
    assert "invalid weight; stored as null" in english
    assert "ogiltig vikt" not in english


def test_the_error_pages_carry_the_document_language():
    with translation.override(SWEDISH):
        body = server_error(RequestFactory().get("/boom/")).content.decode()

    assert '<html lang="sv">' in body


def test_the_selector_carries_the_whole_return_url(client, reader):
    target = "/sessions/?q=push&page=2&from=2026-01-01&to=2026-02-01"

    body = with_language(signed_in(client, reader), SWEDISH).get(target).content.decode()

    assert f'name="next" value="{target.replace("&", "&amp;")}"' in body

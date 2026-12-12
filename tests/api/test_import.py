from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client

from tests.api.conftest import SECRET
from tests.api.test_guards import assert_error
from workouts.models import WorkoutSession

BASE = "/api/v1"
HEADER = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
NEW_CSV = HEADER + "2026-04-01 09:00:00,Leg Day #1,50m,Squat (Barbell),1,100,5,0,0,9.0\n"
BOB_CSV = HEADER + "2026-04-02 09:00:00,Leg Day #1,50m,Deadlift (Barbell),1,120,3,0,0,9.0\n"


def upload(client, text, name="strong.csv", path=""):
    return client.post(
        BASE + "/imports" + path,
        {"csv_file": SimpleUploadedFile(name, text.encode(), content_type="text/csv")},
    )


def test_import_stores_the_file_for_the_token_owner(auth, alice):
    before = WorkoutSession.objects.filter(owner=alice).count()

    response = upload(auth, NEW_CSV)

    assert response.status_code == 200, response.content[:300]
    body = response.json()
    assert body["contract_version"] == "1.0"
    assert body["generated_at"].endswith("Z")
    assert body["added_sessions"] == 1
    assert body["added_sets"] == 1
    assert body["exercises"] == 1
    assert body["skipped_sessions"] == 0
    assert body["skipped_sets"] == 0
    assert body["conflicted"] == 0
    assert response["Cache-Control"] == "no-store"
    assert WorkoutSession.objects.filter(owner=alice).count() == before + 1
    stored = WorkoutSession.objects.get(owner=alice, workout_name="Leg Day #1")
    assert stored.session_date.isoformat() == "2026-04-01"
    assert stored.duration_min == 50
    assert stored.set_count == 1


def test_import_twice_changes_nothing(auth, alice):
    upload(auth, NEW_CSV)
    before = WorkoutSession.objects.filter(owner=alice).count()

    body = upload(auth, NEW_CSV).json()

    assert body["added_sessions"] == 0
    assert body["added_sets"] == 0
    assert body["skipped_sets"] == 1
    assert WorkoutSession.objects.filter(owner=alice).count() == before


def test_import_is_scoped_to_the_token_owner(client, alice, bob):
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer synthetic-token-for-bob"

    assert upload(client, BOB_CSV).status_code == 200

    assert WorkoutSession.objects.filter(owner=bob, workout_name="Leg Day #1").exists()
    assert not WorkoutSession.objects.filter(owner=alice, workout_name="Leg Day #1").exists()


def test_import_rejects_unreadable_files(auth, alice):
    before = WorkoutSession.objects.filter(owner=alice).count()

    assert_error(upload(auth, ""), 422, "validation_error")
    assert_error(upload(auth, "Date,Nope\n2026-01-05,1\n"), 422, "validation_error")
    unreadable = auth.post(
        BASE + "/imports",
        {"csv_file": SimpleUploadedFile("strong.csv", b"\xff\xfe\x00bad", content_type="text/csv")},
    )
    body = assert_error(unreadable, 422, "validation_error")
    assert body["error"]["message"] == "The file is not UTF-8 text."
    assert WorkoutSession.objects.filter(owner=alice).count() == before


def test_import_requires_a_token():
    response = upload(Client(), NEW_CSV)

    assert_error(response, 401, "invalid_credentials")


def test_import_guards(auth):
    assert_error(auth.get(BASE + "/imports"), 405, "method_not_allowed")
    assert_error(auth.put(BASE + "/imports"), 405, "method_not_allowed")
    assert_error(auth.post(BASE + "/summary"), 405, "method_not_allowed")
    assert_error(auth.delete(BASE + "/imports"), 405, "method_not_allowed")

    as_json = auth.generic("POST", BASE + "/imports", data=b"{}", content_type="application/json")
    assert_error(as_json, 415, "unsupported_media_type")

    oversized = auth.generic(
        "POST",
        BASE + "/imports",
        data=b"x",
        content_type="multipart/form-data; boundary=x",
        CONTENT_LENGTH=str(10 * 1024 * 1024 + 1),
    )
    assert_error(oversized, 413, "payload_too_large")


def test_import_appears_in_the_schema(auth):
    paths = auth.get(BASE + "/openapi.json").json()["paths"]

    assert "post" in paths["/api/v1/imports"]
    assert "multipart/form-data" in paths["/api/v1/imports"]["post"]["requestBody"]["content"]


def test_import_works_without_a_csrf_token(alice):
    client = Client(enforce_csrf_checks=True)
    client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {SECRET}"

    assert upload(client, NEW_CSV).status_code == 200


def test_import_rejects_unknown_query_parameters(auth, alice):
    before = WorkoutSession.objects.filter(owner=alice).count()

    assert_error(upload(auth, NEW_CSV, path="?dry_run=true"), 422, "validation_error")
    assert WorkoutSession.objects.filter(owner=alice).count() == before


def test_import_needs_the_file_part(auth):
    assert_error(auth.post(BASE + "/imports", {}), 422, "validation_error")
    assert_error(auth.post(BASE + "/imports", {"csv_file": NEW_CSV}), 422, "validation_error")


def test_import_reports_a_malformed_multipart_body_as_a_bad_request(auth):
    response = auth.generic(
        "POST", BASE + "/imports", data=b"junk", content_type="multipart/form-data"
    )

    assert_error(response, 400, "bad_request")


def test_import_reports_an_oversized_form_field_as_payload_too_large(auth):
    response = auth.post(BASE + "/imports", {"csv_file": "x" * (3 * 1024 * 1024)})

    assert_error(response, 413, "payload_too_large")


def test_import_reports_a_concurrent_import_as_a_conflict(auth):
    with mock.patch(
        "api.routers.imports.import_workouts_csv",
        side_effect=IntegrityError("UNIQUE constraint failed"),
    ):
        body = assert_error(upload(auth, NEW_CSV), 409, "conflict")

    assert "retry" in body["error"]["message"].lower()


def test_import_rejects_an_anonymous_malformed_body_before_parsing_it():
    client = Client()

    assert_error(
        client.generic("POST", BASE + "/imports", data=b"junk", content_type="multipart/form-data"),
        401,
        "invalid_credentials",
    )

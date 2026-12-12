import hashlib

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from api.contract import CONTRACT_VERSION
from tests.api.conftest import make_user
from tests.api.test_guards import assert_error
from workouts.models import ApiToken

BASE = "/api/v1"


def test_envelope_and_healthz(auth, client):
    health = client.get(BASE + "/healthz", HTTP_AUTHORIZATION="")
    assert health.status_code == 200
    assert health.json() == {
        "contract_version": CONTRACT_VERSION,
        "generated_at": health.json()["generated_at"],
        "status": "ok",
    }
    assert health["Cache-Control"] == "no-store"

    me = auth.get(BASE + "/me")
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert isinstance(me.json()["id"], int)


def test_reference_values(auth):
    assert auth.get(BASE + "/programs").json()["items"] == ["Pull Day", "Push Day"]
    assert auth.get(BASE + "/exercises").json()["items"] == [
        "Bench Press (Barbell)",
        "Chest Fly",
        "Overhead Press",
        "Pull Up",
        "Seated Row (Cable)",
    ]
    assert auth.get(BASE + "/muscle-groups").json()["items"] == [
        "Chest",
        "Lats",
        "Shoulders",
        "Upper Back",
    ]


def test_summary(auth):
    body = auth.get(BASE + "/summary").json()
    assert body["sessions"] == 3
    assert body["sets"] == 7
    assert body["volume_kg"] == 1992.5
    assert body["volume_t"] == 1.99
    assert body["hours"] == 2.68
    assert body["sessions_per_week"] == 0.72
    assert body["avg_volume_per_session"] == 664.17
    assert body["avg_session_min"] == 53.67
    assert isinstance(body["days_since_last_session"], int)

    filtered = auth.get(BASE + "/summary?program=Push Day&start=2026-02-01&end=2026-02-28").json()
    assert filtered["sessions"] == 1
    assert filtered["volume_kg"] == 745.0


def test_series_volume_and_moving_average(auth):
    body = auth.get(BASE + "/series/volume?bucket=week").json()
    assert body["bucket"] == "week"
    assert body["group_by"] is None
    assert [item["bucket_start"] for item in body["items"]] == [
        "2026-01-05",
        "2026-01-12",
        "2026-01-19",
        "2026-01-26",
        "2026-02-02",
    ]
    assert [item["value"] for item in body["items"]] == [1247.5, 0.0, 0.0, 0.0, 745.0]
    assert all(item["groups"] is None for item in body["items"])
    assert all(item["value_4wma"] is None for item in body["items"])

    grouped = auth.get(BASE + "/series/volume?bucket=week&group_by=muscle").json()
    first = grouped["items"][0]
    assert {group["key"]: group["value"] for group in first["groups"]} == {
        "Chest": 647.5,
        "Lats": 0.0,
        "Shoulders": 0.0,
        "Upper Back": 600.0,
    }

    averaged = auth.get(BASE + "/series/volume?bucket=week&moving_average=true").json()
    values = [item["value_4wma"] for item in averaged["items"]]
    assert values[:3] == [None, None, None]
    assert values[3:] == [311.88, 186.25]


def test_series_other_metrics(auth):
    sessions = auth.get(BASE + "/series/sessions?bucket=month&group_by=program").json()
    assert [item["value"] for item in sessions["items"]] == [2, 1]
    assert all(item["groups"] is not None for item in sessions["items"])

    per_session = auth.get(BASE + "/series/volume-per-session?bucket=month").json()
    assert [item["value"] for item in per_session["items"]] == [623.75, 745.0]

    training = auth.get(BASE + "/series/training-time?bucket=month").json()
    assert [item["value"] for item in training["items"]] == [1.93, 0.75]


def test_series_date_range_cap_scales_with_the_bucket(auth):
    long_range = "start=2010-01-01&end=2026-01-01"

    monthly = auth.get(BASE + f"/series/sessions?bucket=month&{long_range}")
    assert monthly.status_code == 200, monthly.content[:300]
    body = monthly.json()
    assert body["count"] == 193
    assert body["items"][0]["bucket_start"] == "2010-01-01"
    assert body["items"][-1]["bucket_start"] == "2026-01-01"

    yearly = auth.get(BASE + f"/series/sessions?bucket=year&{long_range}").json()
    assert yearly["count"] == 17

    weekly = auth.get(BASE + f"/series/sessions?bucket=week&{long_range}")
    assert weekly.status_code == 200, weekly.content[:300]
    assert len(weekly.json()["items"]) > 193

    assert_error(
        auth.get(BASE + f"/series/sessions?bucket=day&{long_range}"), 422, "validation_error"
    )
    assert_error(
        auth.get(BASE + "/series/sessions?bucket=week&start=1900-01-01&end=2026-01-01"),
        422,
        "validation_error",
    )
    assert_error(
        auth.get(BASE + "/summary?start=2010-01-01&end=2020-01-01"), 422, "validation_error"
    )


def test_breakdowns(auth):
    weekday = auth.get(BASE + "/breakdown/weekday").json()["items"]
    assert [row["key"] for row in weekday] == [
        "Monday",
        "Tuesday",
        "Wednesday",
        "Thursday",
        "Friday",
        "Saturday",
        "Sunday",
    ]
    monday = weekday[0]
    assert (monday["sessions"], monday["sets"], monday["volume_kg"]) == (2, 5, 1392.5)

    program = auth.get(BASE + "/breakdown/program").json()["items"]
    assert [(row["key"], row["volume_kg"]) for row in program] == [
        ("Push Day", 1392.5),
        ("Pull Day", 600.0),
    ]

    muscle = auth.get(BASE + "/breakdown/muscle").json()["items"]
    assert [(row["key"], row["sets"]) for row in muscle] == [
        ("Chest", 4),
        ("Upper Back", 1),
        ("Shoulders", 1),
        ("Lats", 1),
    ]

    exercises = auth.get(BASE + "/breakdown/exercises?limit=1").json()
    assert exercises["count"] == 5
    assert len(exercises["items"]) == 1
    assert exercises["items"][0]["key"] == "Bench Press (Barbell)"


def test_exercise_endpoints(auth):
    name = "Bench%20Press%20(Barbell)"
    progress = auth.get(BASE + f"/exercises/{name}/progress").json()["items"]
    assert progress == [
        {
            "date": "2026-01-05",
            "session_id": None,
            "sets": 2,
            "best_est_1rm_kg": 93.33,
            "top_weight_kg": 82.5,
            "max_reps": 5,
            "best_set_volume_kg": 400.0,
            "volume_kg": 647.5,
        },
        {
            "date": "2026-02-02",
            "session_id": None,
            "sets": 1,
            "best_est_1rm_kg": 99.17,
            "top_weight_kg": 85.0,
            "max_reps": 5,
            "best_set_volume_kg": 425.0,
            "volume_kg": 425.0,
        },
    ]

    records = auth.get(BASE + f"/exercises/{name}/records").json()["items"]
    assert [(row["reps"], row["set_count"], row["top_weight_kg"]) for row in records] == [
        (3, 1, 82.5),
        (5, 2, 85.0),
    ]

    sets = auth.get(BASE + f"/exercises/{name}/sets").json()
    assert sets["count"] == 3
    assert all(row["exercise"] == "Bench Press (Barbell)" for row in sets["items"])


def test_records(auth):
    est = auth.get(BASE + "/records/est-1rm").json()["items"]
    assert [(row["exercise"], row["est_1rm_kg"]) for row in est] == [
        ("Bench Press (Barbell)", 99.17),
        ("Seated Row (Cable)", 80.0),
        ("Overhead Press", 50.67),
    ]
    assert "Chest Fly" not in {row["exercise"] for row in est}

    bodyweight = auth.get(BASE + "/records/bodyweight").json()["items"]
    assert {row["exercise"] for row in bodyweight} == {"Chest Fly", "Pull Up"}
    assert all(row["reps"] == 0 for row in bodyweight)


def test_yearly_and_pace(auth):
    yearly = auth.get(BASE + "/yearly").json()
    assert yearly["items"] == [
        {
            "year": 2026,
            "sessions": 3,
            "sets": 7,
            "volume_kg": 1992.5,
            "volume_t": 1.99,
            "hours": 2.68,
        }
    ]

    pace = auth.get(BASE + "/yearly/pace?year=2026&as_of=2026-03-01").json()
    assert pace["year"] == 2026
    assert pace["ytd"]["sessions"] == 3
    assert pace["last_year_to_date"]["sessions"] == 0
    assert pace["projected"]["sessions"] == 18.25
    assert pace["projected"]["volume_kg"] == 12121.04
    assert pace["needed_per_week"]["volume_kg"] == 0.0
    assert pace["pace"][0]["cumulative_volume_kg"] == 1992.5


def test_raw_sessions_filters_and_detail(auth, alice, bob, client):
    sessions = auth.get(BASE + "/sessions").json()
    assert [row["workout_name"] for row in sessions["items"]] == [
        "Push Day #1",
        "Pull Day #2",
        "Push Day #2",
    ]
    first_id = sessions["items"][0]["id"]

    assert auth.get(BASE + "/sessions?program=Push Day").json()["count"] == 2
    assert auth.get(BASE + "/sessions?exercise=Bench%20Press%20(Barbell)").json()["count"] == 2
    assert auth.get(BASE + "/sessions?muscle=Chest").json()["count"] == 2
    assert auth.get(BASE + "/sessions?weighted=true").json()["count"] == 3
    assert auth.get(BASE + "/sessions?weighted=false").json()["count"] == 0

    detail = auth.get(BASE + f"/sessions/{first_id}").json()
    assert detail["workout_name"] == "Push Day #1"
    assert len(detail["sets"]) == 3
    assert detail["sets"][0]["muscle_group"] == "Chest"

    other = client.get(
        BASE + f"/sessions/{first_id}", HTTP_AUTHORIZATION="Bearer synthetic-token-for-bob"
    )
    assert other.status_code == 404
    assert other.json()["error"]["code"] == "not_found"


def test_raw_sets_filters_and_sort(auth):
    sets = auth.get(BASE + "/sets").json()
    assert sets["count"] == 7
    assert auth.get(BASE + "/sets?weighted=false").json()["count"] == 2
    assert auth.get(BASE + "/sets?muscle=Chest").json()["count"] == 4
    assert auth.get(BASE + "/sets?program=Pull Day").json()["count"] == 2

    descending = auth.get(BASE + "/sets?sort=-volume").json()["items"]
    assert descending[0]["volume_kg"] == 600.0
    assert [row["volume_kg"] for row in descending][-2:] == [0.0, 0.0]

    exercise = auth.get(BASE + "/sets?exercise=Seated%20Row%20(Cable)").json()
    assert exercise["count"] == 1
    assert exercise["items"][0]["rpe"] == 9.0


@pytest.mark.django_db
def test_empty_owner_gets_empty_but_valid_responses(client):
    secret = "empty-owner-secret"
    user = get_user_model().objects.create_user(username="empty", password="x")
    ApiToken.objects.create(
        owner=user,
        name="reader",
        key_hash=hashlib.sha256(secret.encode()).hexdigest(),
        prefix=secret[:8],
    )
    client.defaults["HTTP_AUTHORIZATION"] = f"Bearer {secret}"

    assert client.get(BASE + "/summary").json()["sessions"] == 0
    assert client.get(BASE + "/series/volume").json()["items"] == []
    assert client.get(BASE + "/sets").json()["count"] == 0
    assert client.get(BASE + "/yearly/pace").json()["pace"] == []
    assert client.get(BASE + "/records/est-1rm").json()["items"] == []


def test_owner_scoping_every_endpoint(client, bob):
    endpoints = [
        "/programs",
        "/exercises",
        "/muscle-groups",
        "/summary",
        "/series/volume?group_by=muscle",
        "/breakdown/muscle",
        "/exercise-progress",
        "/records/est-1rm",
        "/records/bodyweight",
        "/records/personal-bests",
        "/yearly",
        "/yearly/pace",
        "/yearly/weekly-sessions",
        "/sessions",
        "/sets",
    ]
    headers = {"HTTP_AUTHORIZATION": "Bearer synthetic-token-for-bob"}
    for endpoint in endpoints:
        response = client.get(BASE + endpoint, **headers)
        assert response.status_code == 200, endpoint
        serialized = str(response.json())
        assert "Bench Press" not in serialized, endpoint
        assert "Push Day" not in serialized, endpoint
        assert "Chest Fly" not in serialized, endpoint

    assert client.get(BASE + "/programs", **headers).json()["items"] == ["Secret Session"]
    assert client.get(BASE + "/exercises", **headers).json()["items"] == ["Squat (Barbell)"]
    assert client.get(BASE + "/sessions", **headers).json()["count"] == 1


def test_program_filters_series_breakdowns_and_yearly(auth):
    volume = auth.get(BASE + "/series/volume?bucket=week&program=Pull%20Day").json()
    assert volume["items"] == [
        {"bucket_start": "2026-01-05", "value": 600.0, "groups": None, "value_4wma": None}
    ]

    sessions = auth.get(
        BASE + "/series/sessions?bucket=week&group_by=program&program=Push%20Day"
    ).json()
    assert [item["value"] for item in sessions["items"]] == [1.0, 0.0, 0.0, 0.0, 1.0]
    assert sessions["items"][0]["groups"] == [{"key": "Push Day", "value": 1.0}]

    muscle = auth.get(BASE + "/breakdown/muscle?program=Push%20Day").json()
    assert [
        (row["key"], row["sessions"], row["sets"], row["volume_kg"]) for row in muscle["items"]
    ] == [("Chest", 2, 4, 1072.5), ("Shoulders", 1, 1, 320.0)]

    weekday = auth.get(BASE + "/breakdown/weekday?program=Pull%20Day").json()
    assert [row["sessions"] for row in weekday["items"]] == [0, 0, 1, 0, 0, 0, 0]

    yearly = auth.get(BASE + "/yearly?program=Pull%20Day").json()
    assert yearly["items"] == [
        {
            "year": 2026,
            "sessions": 1,
            "sets": 2,
            "volume_kg": 600.0,
            "volume_t": 0.6,
            "hours": 1.03,
        }
    ]


def test_records_accept_range_and_program(auth):
    est = auth.get(BASE + "/records/est-1rm?start=2026-02-01&program=Push%20Day").json()
    assert [(row["exercise"], row["est_1rm_kg"]) for row in est["items"]] == [
        ("Bench Press (Barbell)", 99.17),
        ("Overhead Press", 50.67),
    ]

    bodyweight = auth.get(BASE + "/records/bodyweight?program=Pull%20Day").json()
    assert [row["exercise"] for row in bodyweight["items"]] == ["Pull Up"]


def test_progress_can_group_by_session(auth):
    items = auth.get(
        BASE + "/exercises/Bench%20Press%20(Barbell)/progress?group_by=session"
    ).json()["items"]
    assert [(row["date"], row["sets"]) for row in items] == [("2026-01-05", 2), ("2026-02-02", 1)]
    assert all(row["session_id"] is not None for row in items)
    assert items[0]["session_id"] != items[1]["session_id"]


def test_curve_stops_at_the_cutoff(auth):
    response = auth.get(BASE + "/yearly/curve?year=2026&as_of=2026-03-01&years=2026").json()
    assert response["year"] == 2026
    assert response["years"] == [2026]
    assert response["count"] == 60
    items = response["items"]
    assert items[0] == {
        "year": 2026,
        "date": "2026-01-01",
        "day_of_year": 1,
        "sessions": 0,
        "cumulative_sessions": 0,
        "cumulative_volume_kg": 0.0,
    }
    assert items[-1]["date"] == "2026-03-01"
    assert items[-1]["day_of_year"] == 60
    assert items[-1]["cumulative_sessions"] == 3
    assert items[-1]["cumulative_volume_kg"] == 1992.5
    assert [row["day_of_year"] for row in items if row["sessions"]] == [5, 7, 33]


@pytest.mark.django_db
def test_curve_covers_whole_earlier_years(client):
    csv_text = (
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2025-06-01 09:00:00,Push Day #1,60m,Bench Press (Barbell),1,80,5,0,0,\n"
        "2026-01-05 09:00:00,Push Day #1,60m,Bench Press (Barbell),1,80,5,0,0,\n"
    )
    make_user("carol", csv_text, "synthetic-token-for-carol")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer synthetic-token-for-carol"

    body = client.get(BASE + "/yearly/curve?year=2026&as_of=2026-01-10&years=2025,2026").json()
    items = body["items"]
    assert body["years"] == [2025, 2026]
    assert len(items) == 365 + 10
    assert [row["year"] for row in items[:365]] == [2025] * 365
    assert items[364]["day_of_year"] == 365
    assert items[364]["cumulative_sessions"] == 1
    assert items[-1]["year"] == 2026
    assert items[-1]["day_of_year"] == 10
    assert items[-1]["cumulative_sessions"] == 1


def test_exercise_progress_summary(auth):
    body = auth.get(BASE + "/exercise-progress").json()
    rows = {row["exercise"]: row for row in body["items"]}
    assert body["count"] == len(rows) == 5
    assert rows["Bench Press (Barbell)"] == {
        "exercise": "Bench Press (Barbell)",
        "muscle_group": "Chest",
        "sessions": 2,
        "sets": 3,
        "weighted": True,
        "first_value": 400.0,
        "last_value": 425.0,
        "best_value": 425.0,
        "tonnage_kg": 1072.5,
        "best_date": "2026-02-02",
        "best_est_1rm_kg": 99.17,
        "best_est_1rm_date": "2026-02-02",
        "last_change_date": "2026-02-02",
        "last_change_direction": "up",
    }
    assert body["items"][0]["exercise"] == "Bench Press (Barbell)"
    assert [row["exercise"] for row in body["items"][1:]] == [
        "Chest Fly",
        "Overhead Press",
        "Pull Up",
        "Seated Row (Cable)",
    ]

    chest = rows["Chest Fly"]
    assert chest["weighted"] is False
    assert chest["best_value"] == 0.0
    assert chest["best_est_1rm_kg"] is None
    assert chest["last_change_date"] is None


def test_exercise_progress_orders_same_day_workouts_by_start_time(client, db):
    make_user(
        "same-day-progress",
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2026-01-05 18:00:00,Evening,30m,Bench Press,1,80,5,0,0,\n"
        "2026-01-05 09:00:00,Morning,30m,Bench Press,1,100,5,0,0,\n",
        "synthetic-same-day-progress",
    )

    response = client.get(
        BASE + "/exercise-progress", HTTP_AUTHORIZATION="Bearer synthetic-same-day-progress"
    )
    item = response.json()["items"][0]
    assert item["first_value"] == 500
    assert item["last_value"] == 400
    assert item["last_change_direction"] == "down"


def test_exercise_progress_filters_and_guards(auth):
    push = auth.get(BASE + "/exercise-progress?program=Push Day").json()
    assert [row["exercise"] for row in push["items"]] == [
        "Bench Press (Barbell)",
        "Chest Fly",
        "Overhead Press",
    ]

    ranged = auth.get(BASE + "/exercise-progress?start=2026-01-01&end=2026-01-31").json()
    rows = {row["exercise"]: row for row in ranged["items"]}
    assert set(rows) == {"Bench Press (Barbell)", "Chest Fly", "Pull Up", "Seated Row (Cable)"}
    assert rows["Bench Press (Barbell)"]["sessions"] == 1
    assert rows["Bench Press (Barbell)"]["sets"] == 2
    assert rows["Bench Press (Barbell)"]["last_change_date"] is None
    assert rows["Bench Press (Barbell)"]["best_value"] == 400.0

    assert_error(
        auth.get(BASE + "/exercise-progress?start=2020-01-01&end=2026-01-01"),
        422,
        "validation_error",
    )
    assert_error(
        auth.get(BASE + "/exercise-progress?program=Push%20Day&sort=odd"),
        422,
        "validation_error",
    )


def test_progress_reports_the_best_set_of_each_session(auth):
    body = auth.get(BASE + "/exercises/Bench%20Press%20(Barbell)/progress").json()
    assert [item["best_set_volume_kg"] for item in body["items"]] == [400.0, 425.0]
    assert [item["volume_kg"] for item in body["items"]] == [647.5, 425.0]


def test_weekly_sessions_buckets_by_iso_week(auth):
    body = auth.get(
        BASE + "/yearly/weekly-sessions?year=2026&as_of=2026-03-01&years=2025,2026"
    ).json()
    assert body["year"] == 2026
    assert body["years"] == [2025, 2026]
    assert body["count"] == 52 + 9
    assert body["items"][0] == {
        "year": 2025,
        "week": 1,
        "week_start": "2024-12-30",
        "sessions": 0,
    }
    current = [row for row in body["items"] if row["year"] == 2026]
    assert [(row["week"], row["sessions"]) for row in current if row["sessions"]] == [
        (2, 2),
        (6, 1),
    ]
    assert current[-1]["week"] == 9
    assert current[-1]["week_start"] == "2026-02-23"
    assert sum(row["sessions"] for row in current) == 3


def test_weekly_sessions_excludes_workouts_later_in_the_cutoff_week(auth):
    body = auth.get(BASE + "/yearly/weekly-sessions?as_of=2026-01-05&years=2026").json()

    assert body["count"] == 2
    assert body["items"][-1] == {
        "year": 2026,
        "week": 2,
        "week_start": "2026-01-05",
        "sessions": 1,
    }


def test_weekly_sessions_keeps_workouts_in_their_iso_year_at_new_year(client, db):
    make_user(
        "iso-weeks",
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2021-01-01 09:00:00,Upper,30m,Bench Press,1,80,5,0,0,\n"
        "2021-01-04 09:00:00,Upper,30m,Bench Press,1,80,5,0,0,\n",
        "synthetic-iso-weeks",
    )

    response = client.get(
        BASE + "/yearly/weekly-sessions?as_of=2021-01-04&years=2020,2021",
        HTTP_AUTHORIZATION="Bearer synthetic-iso-weeks",
    )
    items = response.json()["items"]
    assert [
        (item["year"], item["week"], item["sessions"]) for item in items if item["sessions"]
    ] == [
        (2020, 53, 1),
        (2021, 1, 1),
    ]


def test_weekly_sessions_defaults_and_program_filter(auth):
    body = auth.get(BASE + "/yearly/weekly-sessions?as_of=2026-03-01").json()
    assert body["years"] == [2023, 2024, 2025, 2026]
    assert body["count"] == 52 + 52 + 52 + 9

    push = auth.get(BASE + "/yearly/weekly-sessions?as_of=2026-03-01&program=Push Day").json()
    pull = auth.get(BASE + "/yearly/weekly-sessions?as_of=2026-03-01&program=Pull Day").json()
    assert sum(row["sessions"] for row in push["items"]) == 2
    assert sum(row["sessions"] for row in pull["items"]) == 1
    whole_year = auth.get(
        BASE + "/yearly/weekly-sessions?year=2025&as_of=2026-12-31&years=2025"
    ).json()
    assert whole_year["count"] == 52


def test_weekly_sessions_rejects_unusable_years(auth):
    this_year = timezone.localdate().year
    next_year = this_year + 1
    window = ",".join(str(year) for year in range(this_year - 3, next_year + 1))
    assert_error(
        auth.get(BASE + f"/yearly/weekly-sessions?year={this_year}&years={next_year}"),
        422,
        "validation_error",
    )
    assert_error(
        auth.get(BASE + f"/yearly/weekly-sessions?years={window}"),
        422,
        "validation_error",
    )


def test_curve_defaults_to_four_years_ending_at_the_compared_year(auth):
    body = auth.get(BASE + "/yearly/curve?year=2026&as_of=2026-03-01").json()
    assert body["years"] == [2023, 2024, 2025, 2026]
    assert body["count"] == 365 + 366 + 365 + 60
    assert body["items"][-1]["date"] == "2026-03-01"


def test_an_empty_program_behaves_like_no_filter(auth):
    unfiltered = auth.get(BASE + "/summary").json()
    empty = auth.get(BASE + "/summary?program=").json()
    for field in ("sessions", "sets", "volume_kg", "hours"):
        assert empty[field] == unfiltered[field]

    assert (
        auth.get(BASE + "/yearly/pace?program=").json()["ytd"]
        == auth.get(BASE + "/yearly/pace").json()["ytd"]
    )
    assert (
        auth.get(BASE + "/breakdown/muscle?program=").json()["items"]
        == auth.get(BASE + "/breakdown/muscle").json()["items"]
    )


@pytest.mark.django_db
def test_curve_includes_a_selected_year_without_sessions(client):
    csv_text = (
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2025-06-01 09:00:00,Push Day #1,60m,Bench Press (Barbell),1,80,5,0,0,\n"
    )
    make_user("dave", csv_text, "synthetic-token-for-dave")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer synthetic-token-for-dave"

    body = client.get(BASE + "/yearly/curve?year=2026&as_of=2026-03-01&years=2025,2026").json()
    assert {row["year"] for row in body["items"]} == {2025, 2026}
    assert len([row for row in body["items"] if row["year"] == 2026]) == 60
    assert all(row["cumulative_sessions"] == 0 for row in body["items"] if row["year"] == 2026)


@pytest.mark.django_db
def test_curve_stops_at_the_final_supported_date(auth):
    response = auth.get(BASE + "/yearly/curve?year=9999&as_of=9999-12-31&years=9999")

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 365
    assert items[-1]["date"] == "9999-12-31"
    assert items[-1]["day_of_year"] == 365
    assert not any(row["sessions"] for row in items)


@pytest.mark.django_db
def test_curve_rejects_unusable_year_selections(auth):
    for query in [
        "years=2026,abc",
        "years=2024,,2025",
        "years=1",
        "years=2027",
        "years=2016,2017,2018,2019,2020,2021,2022,2023,2024,2025,2026",
    ]:
        response = auth.get(BASE + f"/yearly/curve?year=2026&{query}")
        assert response.status_code == 422, (query, response.content[:200])
        assert response.json()["error"]["code"] == "validation_error"


def test_curve_orders_and_deduplicates_requested_years(auth):
    body = auth.get(BASE + "/yearly/curve?year=2026&as_of=2026-01-02&years=2025,2026,2025").json()
    assert body["years"] == [2025, 2026]
    assert body["items"][0]["year"] == 2025
    assert body["items"][-1]["year"] == 2026


def test_exercise_endpoints_accept_a_program_filter(auth):
    name = "Bench%20Press%20(Barbell)"
    push = auth.get(BASE + f"/exercises/{name}/progress?program=Push%20Day").json()
    unfiltered = auth.get(BASE + f"/exercises/{name}/progress").json()
    assert [row["volume_kg"] for row in push["items"]] == [
        row["volume_kg"] for row in unfiltered["items"]
    ]

    other = auth.get(BASE + f"/exercises/{name}/progress?program=Pull%20Day").json()
    assert other == {
        "contract_version": "1.0",
        "generated_at": other["generated_at"],
        "count": 0,
        "items": [],
    }

    assert auth.get(BASE + f"/exercises/{name}/records?program=Pull%20Day").json()["count"] == 0
    assert auth.get(BASE + f"/exercises/{name}/records?program=Push%20Day").json()["count"] == 2


@pytest.mark.django_db
def test_curve_rejects_a_year_with_too_many_digits(auth):
    response = auth.get(BASE + "/yearly/curve?year=2026&years=" + "9" * 5000)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_personal_bests_compare_with_prior_history(auth):
    body = auth.get(
        BASE + "/records/personal-bests?start=2026-02-01&end=2026-02-28&kind=strength"
    ).json()
    assert body["count"] == 2
    bench, press = body["items"]
    assert (bench["exercise"], bench["kind"], bench["value"]) == (
        "Bench Press (Barbell)",
        "strength",
        99.17,
    )
    assert bench["previous_value"] == 93.33
    assert bench["improvement"] == 5.84
    assert bench["is_personal_best"] is True
    assert (bench["reps"], bench["weight_kg"]) == (5, 85.0)
    assert bench["set_time"].endswith("Z")
    assert (press["exercise"], press["value"], press["previous_value"]) == (
        "Overhead Press",
        50.67,
        None,
    )
    assert press["improvement"] is None
    assert press["is_personal_best"] is False


def test_personal_bests_default_to_both_kinds_and_all_time(auth):
    body = auth.get(BASE + "/records/personal-bests").json()
    assert body["count"] == 5
    strengths = [row for row in body["items"] if row["kind"] == "strength"]
    bodyweights = [row for row in body["items"] if row["kind"] == "bodyweight"]
    assert [row["exercise"] for row in strengths] == [
        "Bench Press (Barbell)",
        "Seated Row (Cable)",
        "Overhead Press",
    ]
    assert [row["exercise"] for row in bodyweights] == ["Chest Fly", "Pull Up"]
    assert all(row["previous_value"] is None for row in body["items"])
    assert all(row["is_personal_best"] is False for row in body["items"])
    assert all(row["weight_kg"] is None for row in bodyweights)

    only_bodyweight = auth.get(BASE + "/records/personal-bests?kind=bodyweight").json()
    assert only_bodyweight["count"] == 2
    assert {row["kind"] for row in only_bodyweight["items"]} == {"bodyweight"}


def test_personal_bests_agree_with_record_endpoints(auth):
    query = "/personal-bests?start=2026-01-01&end=2026-02-28&program=Push%20Day"
    bests = auth.get(BASE + "/records" + query).json()["items"]
    strength = {row["exercise"]: row["value"] for row in bests if row["kind"] == "strength"}
    bodyweight = {row["exercise"]: row["value"] for row in bests if row["kind"] == "bodyweight"}
    records = auth.get(
        BASE + "/records/est-1rm?start=2026-01-01&end=2026-02-28&program=Push%20Day"
    ).json()
    assert strength == {row["exercise"]: row["est_1rm_kg"] for row in records["items"]}
    body = auth.get(
        BASE + "/records/bodyweight?start=2026-01-01&end=2026-02-28&program=Push%20Day"
    ).json()
    assert bodyweight == {row["exercise"]: row["reps"] for row in body["items"]}


@pytest.mark.django_db
def test_personal_bests_first_record_and_tie(client):
    user = make_user(
        "bests",
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2026-01-05 09:00:00,Push,30m,Bench Press,1,80,5,0,0,8.0\n"
        "2026-02-05 09:00:00,Push,30m,Bench Press,1,80,5,0,0,8.0\n"
        "2026-03-05 09:00:00,Push,30m,Bench Press,1,85,5,0,0,8.0\n",
        "bests-secret",
    )
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer bests-secret"

    first = client.get(BASE + "/records/personal-bests?start=2026-01-01&end=2026-01-31").json()
    assert first["items"][0]["previous_value"] is None
    assert first["items"][0]["is_personal_best"] is False

    tie = client.get(BASE + "/records/personal-bests?start=2026-02-01&end=2026-02-28").json()
    assert tie["items"][0]["previous_value"] == first["items"][0]["value"]
    assert tie["items"][0]["improvement"] == 0
    assert tie["items"][0]["is_personal_best"] is False

    later = client.get(BASE + "/records/personal-bests?start=2026-03-01&end=2026-03-31").json()
    assert later["items"][0]["is_personal_best"] is True
    assert user.username == "bests"


@pytest.mark.django_db
def test_record_ties_choose_the_most_recent_set(client):
    make_user(
        "ties",
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
        "2026-01-05 09:00:00,Push,30m,Bench Press,1,80,5,0,0,8.0\n"
        "2026-02-05 09:00:00,Push,30m,Bench Press,1,80,5,0,0,8.0\n"
        "2026-01-06 09:00:00,Pull,30m,Pull Up,1,,10,100,10,8.0\n"
        "2026-02-06 09:00:00,Pull,30m,Pull Up,1,,10,200,20,8.0\n",
        "ties-secret",
    )
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer ties-secret"

    strength = client.get(BASE + "/records/est-1rm").json()["items"]
    bench = next(row for row in strength if row["exercise"] == "Bench Press")
    assert bench["set_time"].startswith("2026-02-05")

    bodyweight = client.get(BASE + "/records/bodyweight").json()["items"]
    pull_up = next(row for row in bodyweight if row["exercise"] == "Pull Up")
    assert pull_up["set_time"].startswith("2026-02-06")
    assert (pull_up["seconds"], pull_up["distance"]) == (20.0, 200.0)

    bests = client.get(
        BASE + "/records/personal-bests?kind=bodyweight&start=2026-01-01&end=2026-12-31"
    ).json()["items"]
    pull_best = next(row for row in bests if row["exercise"] == "Pull Up")
    assert pull_best["set_time"].startswith("2026-02-06")


SECOND_FIXTURE_CSV = (
    "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE\n"
    "2026-03-01 10:00:00,Upper #1,40m,Bench Press (Barbell),1,80,5,0,0,8\n"
    "2026-03-01 18:00:00,Upper #2,40m,Bench Press (Barbell),1,80,5,0,0,8\n"
    "2026-03-02 10:00:00,Leg Day #1,50m,Squat (Barbell),1,100,3,0,0,9\n"
)


def test_second_fixture_totals_are_checked_against_hand_arithmetic(client, db):
    make_user("figures", SECOND_FIXTURE_CSV, "figures-secret")
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer figures-secret"

    summary = client.get(BASE + "/summary").json()
    assert summary["sessions"] == 3
    assert summary["sets"] == 3
    assert summary["volume_kg"] == 1100.0
    assert summary["volume_t"] == 1.1
    assert summary["hours"] == 2.17
    assert summary["avg_volume_per_session"] == 366.67

    yearly = client.get(BASE + "/yearly").json()["items"]
    assert len(yearly) == 1
    assert yearly[0]["year"] == 2026
    assert yearly[0]["sessions"] == 3
    assert yearly[0]["sets"] == 3
    assert yearly[0]["volume_kg"] == 1100.0
    assert yearly[0]["hours"] == 2.17

    programs = client.get(BASE + "/breakdown/program").json()["items"]
    assert {row["key"]: (row["sessions"], row["volume_kg"]) for row in programs} == {
        "Upper": (2, 800.0),
        "Leg Day": (1, 300.0),
    }

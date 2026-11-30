from datetime import date, timedelta
from urllib.parse import urlencode

import pytest

from api.queries import (
    exercise_progress_data,
    muscle_totals,
    personal_best_data,
    yearly_data,
)
from workouts.reports import build_report, format_int, series_for_range

BASE = "/api/v1"
TODAY = date(2026, 2, 10)
RANGES = ("30d", "90d", "1y")
PROGRAMS = (None, "Push Day")


def query(values):
    clean = {key: value for key, value in values.items() if value is not None}
    return urlencode(clean)


def report_context(user, range_key, program, section):
    params = {"range": range_key}
    if program:
        params["program"] = program
    return build_report(user, params, TODAY, section=section)


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("program", PROGRAMS)
def test_summary_parity(auth, alice, range_key, program):
    context = report_context(alice, range_key, program, "overview")
    assert context.get("range_empty") is False
    resolved = context["range"]
    body = auth.get(
        BASE
        + "/summary?"
        + query({"start": resolved["start"], "end": resolved["end"], "program": program})
    ).json()
    for key in (
        "sessions",
        "sets",
        "volume_kg",
        "volume_t",
        "hours",
        "sessions_per_week",
        "avg_volume_per_session",
        "avg_session_min",
    ):
        assert body[key] == context["summary"][key], (range_key, program, key)


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("program", PROGRAMS)
def test_series_parity(auth, alice, range_key, program):
    context = report_context(alice, range_key, program, "progress")
    resolved = context["range"]
    for metric, series_metric in (
        ("volume", "volume"),
        ("sessions", "sessions"),
        ("time", "training-time"),
    ):
        series = series_for_range(
            alice,
            series_metric,
            resolved["bucket"],
            resolved["start"],
            resolved["end"],
            False,
            program,
        )
        body = auth.get(
            BASE
            + f"/series/{series_metric}?"
            + query(
                {
                    "bucket": resolved["bucket"],
                    "start": resolved["start"],
                    "end": resolved["end"],
                    "program": program,
                }
            )
        ).json()
        normalized = [{**item, "value_4wma": item.get("value_4wma")} for item in series["items"]]
        assert body["items"] == normalized, (range_key, program, metric)


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("program", PROGRAMS)
def test_muscle_parity(auth, alice, range_key, program):
    context = report_context(alice, range_key, program, "balance")
    resolved = context["range"]
    rows = muscle_totals(alice, resolved["start"], resolved["end"], program)
    body = auth.get(
        BASE
        + "/breakdown/muscle?"
        + query(
            {
                "start": resolved["start"],
                "end": resolved["end"],
                "program": program,
                "limit": 1000,
            }
        )
    ).json()
    assert body["count"] == len(rows)
    assert body["items"] == rows


@pytest.mark.parametrize("range_key", RANGES)
@pytest.mark.parametrize("program", PROGRAMS)
def test_personal_best_parity(auth, alice, range_key, program):
    context = report_context(alice, range_key, program, "records")
    resolved = context["range"]
    rows = personal_best_data(alice, resolved["start"], resolved["end"], program)
    body = auth.get(
        BASE
        + "/records/personal-bests?"
        + query(
            {
                "start": resolved["start"],
                "end": resolved["end"],
                "program": program,
            }
        )
    ).json()
    assert body["items"] == rows["items"]


def test_set_progress_parity(auth, alice):
    context = report_context(alice, "90d", None, "progress")
    resolved = context["range"]
    rows = exercise_progress_data(alice, resolved["start"], resolved["end"], None)["items"]
    body = auth.get(
        BASE
        + f"/exercise-progress?start={resolved['start'].isoformat()}"
        + f"&end={resolved['end'].isoformat()}"
    ).json()
    assert body["items"] == rows
    assert context["set_progress"]["count"] == len(rows)
    assert [row["exercise"] for row in context["set_progress"]["rows"]] == [
        item["exercise"] for item in rows
    ]


def test_weekly_card_parity_with_the_sessions_series(auth, alice):
    context = build_report(alice, {"range": "90d"}, TODAY, section="time")
    resolved = context["range"]
    weekly = context["weekly"]
    body = auth.get(
        BASE
        + "/series/sessions?"
        + query({"bucket": "week", "start": resolved["start"], "end": resolved["end"]})
    ).json()
    values = [item["value"] for item in body["items"]]
    assert weekly["sessions"] == format_int(sum(values))
    assert weekly["best_week"] == format_int(max(values))
    assert len(weekly["chart"]["bars"]) == len(body["items"])
    for bar, item in zip(weekly["chart"]["bars"], body["items"], strict=True):
        assert bar["title"].split(": ")[1].split(",")[0] == format_int(item["value"])


def test_custom_range_parity_with_the_previous_window(auth, alice):
    params = {"range": "custom", "from": "2026-01-08", "to": "2026-02-10"}
    context = build_report(alice, params, TODAY, section="overview")
    resolved = context["range"]
    assert resolved["key"] == "custom"
    assert (resolved["start"], resolved["end"]) == (date(2026, 1, 8), date(2026, 2, 10))
    assert resolved["bucket"] == "week"
    assert context["range_empty"] is False
    assert context["comparison"] == "the previous period"

    previous = resolved["previous"]
    span = (resolved["end"] - resolved["start"]).days + 1
    assert previous["end"] == resolved["start"] - timedelta(days=1)
    assert (previous["end"] - previous["start"]).days + 1 == span

    for window, expected in ((resolved, context["summary"]), (previous, context["previous"])):
        body = auth.get(
            BASE + "/summary?" + query({"start": window["start"], "end": window["end"]})
        ).json()
        for key in (
            "sessions",
            "sets",
            "volume_kg",
            "volume_t",
            "hours",
            "sessions_per_week",
            "avg_volume_per_session",
            "avg_session_min",
        ):
            assert body[key] == expected[key], (window["start"], key)

    assert context["summary"]["sessions"] == 1
    assert context["previous"]["sessions"] == 2

    rows = muscle_totals(alice, resolved["start"], resolved["end"], None)
    breakdown = auth.get(
        BASE
        + "/breakdown/muscle?"
        + query({"start": resolved["start"], "end": resolved["end"], "limit": 1000})
    ).json()
    assert breakdown["items"] == rows

    bests = personal_best_data(alice, previous["start"], previous["end"], None)
    body = auth.get(
        BASE
        + "/records/personal-bests?"
        + query({"start": previous["start"], "end": previous["end"]})
    ).json()
    assert body["items"] == bests["items"]


def test_all_range_uses_the_same_numbers_as_dateless_endpoints(auth, alice):
    context = build_report(alice, {"range": "all"}, TODAY, section="overview")
    resolved = context["range"]
    assert resolved["start"] == date(2026, 1, 1)

    summary = auth.get(BASE + "/summary").json()
    assert summary["sessions"] == context["summary"]["sessions"]
    assert summary["sets"] == context["summary"]["sets"]
    assert summary["volume_kg"] == context["summary"]["volume_kg"]
    assert summary["hours"] == context["summary"]["hours"]

    rows = muscle_totals(alice, resolved["start"], resolved["end"], None)
    muscle = auth.get(BASE + "/breakdown/muscle?limit=1000").json()
    assert muscle["items"] == rows

    records = personal_best_data(alice, resolved["start"], resolved["end"], None)
    bests = auth.get(BASE + "/records/personal-bests?start=2026-01-01").json()
    assert bests["items"] == records["items"]

    assert auth.get(BASE + "/yearly").json()["items"] == yearly_data(alice, None)["items"]

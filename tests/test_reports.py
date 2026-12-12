import math
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone, translation

from api.contract import MAX_RANGE_DAYS
from api.queries import summary_data
from workouts.models import Exercise, ExerciseMeta, WorkoutSession, WorkoutSet
from workouts.reports import (
    PER_WEEK,
    RANGE_COMPARISON_LABELS,
    RANGE_DAYS,
    RANGE_KEYS,
    RANGE_LABELS,
    RECORD_KINDS,
    _training_load,
    axis_ticks,
    bar_chart,
    build_exercise_report,
    build_report,
    delta,
    filtered_url,
    line_chart,
    muscle_totals_card,
    nice_max,
    parse_report_params,
    partial_buckets,
    resolve_range,
    series_for_range,
    session_dates,
    session_span,
    shift_months,
    shift_years,
    training_streaks,
    week_slots,
)

TODAY = date(2026, 8, 31)


def test_unknown_range_and_kind_fall_back_to_defaults():
    resolved = resolve_range("nope", TODAY, date(2024, 1, 15))
    assert resolved["key"] == "90d"
    assert resolved["bucket"] == "week"
    assert resolved["start"] == TODAY - timedelta(days=89)
    assert resolved["end"] == TODAY

    params = parse_report_params({"range": "nope", "kind": "nope"})
    assert params["range"] == "90d"
    assert params["kind"] == "strength"


def test_the_removed_year_parameter_is_still_ignored():
    params = parse_report_params({"range": "30d", "year": "2025"})
    assert "year" not in params
    assert params["range"] == "30d"


def test_the_year_card_metric_falls_back_to_volume():
    assert parse_report_params({"metric": "sessions"})["metric"] == "sessions"
    assert parse_report_params({"metric": "time"})["metric"] == "volume"


def test_the_set_progress_sort_falls_back_to_sets():
    assert parse_report_params({"sort": "1rm"})["sort"] == "1rm"
    assert parse_report_params({"sort": "tonnage"})["sort"] == "tonnage"
    assert parse_report_params({"sort": "nope"})["sort"] == "sets"


def test_week_ranges_have_equal_previous_windows():
    for key, days in (("7d", 7), ("30d", 30), ("90d", 90)):
        resolved = resolve_range(key, TODAY, None)
        assert (resolved["end"] - resolved["start"]).days + 1 == days
        assert resolved["start"] == TODAY - timedelta(days=days - 1)
        assert resolved["bucket"] == "week"
        assert resolved["key"] == key
        previous = resolved["previous"]
        assert previous["end"] == resolved["start"] - timedelta(days=1)
        assert (previous["end"] - previous["start"]).days + 1 == days


def test_custom_range_uses_the_dates_it_is_given():
    resolved = resolve_range(
        "custom", TODAY, date(2024, 1, 15), date(2026, 3, 1), date(2026, 4, 15)
    )
    assert resolved["key"] == "custom"
    assert resolved["start"] == date(2026, 3, 1)
    assert resolved["end"] == date(2026, 4, 15)
    assert resolved["bucket"] == "week"
    assert resolved["label"] == "1 Mar – 15 Apr 2026"
    previous = resolved["previous"]
    assert previous["end"] == date(2026, 2, 28)
    assert previous["start"] == date(2026, 1, 14)
    assert (previous["end"] - previous["start"]).days + 1 == 46
    assert resolved["partial"]


def test_custom_range_falls_back_when_dates_are_missing_or_reversed():
    for date_from, date_to in (
        (None, date(2026, 4, 15)),
        (date(2026, 3, 1), None),
        (None, None),
        (date(2026, 4, 15), date(2026, 3, 1)),
    ):
        resolved = resolve_range("custom", TODAY, None, date_from, date_to)
        assert resolved["key"] == "90d"
        assert resolved["start"] == TODAY - timedelta(days=89)
        assert resolved["fallback"] == "invalid"


def test_custom_range_ends_today_and_falls_back_when_it_starts_after_it():
    resolved = resolve_range("custom", TODAY, None, date(2026, 8, 1), TODAY + timedelta(days=45))
    assert resolved["end"] == TODAY
    assert resolved["start"] == date(2026, 8, 1)

    later = resolve_range(
        "custom", TODAY, None, TODAY + timedelta(days=1), TODAY + timedelta(days=9)
    )
    assert later["key"] == "90d"
    assert later["fallback"] == "invalid"


def test_custom_range_without_a_previous_window_keeps_none():
    resolved = resolve_range("custom", TODAY, None, date.min, date.min + timedelta(days=3))
    assert resolved["start"] == date.min
    assert resolved["previous"] is None


def test_custom_range_longer_than_the_contract_falls_back_to_the_default():
    resolved = resolve_range("custom", TODAY, None, date(1990, 1, 1), TODAY)
    assert resolved["key"] == "90d"
    assert resolved["start"] == TODAY - timedelta(days=89)
    assert resolved["bucket"] == "week"
    assert resolved["fallback"] == "too_long"

    at_limit = TODAY - timedelta(days=MAX_RANGE_DAYS - 1)
    allowed = resolve_range("custom", TODAY, None, at_limit, TODAY)
    assert allowed["key"] == "custom"
    assert allowed["start"] == at_limit
    assert "fallback" not in allowed
    assert len(allowed["partial"]) <= MAX_RANGE_DAYS


def test_year_range_clamps_leap_day_and_uses_months():
    resolved = resolve_range("1y", date(2028, 2, 29), None)
    assert resolved["start"] == date(2027, 3, 1)
    assert resolved["bucket"] == "month"
    assert shift_years(date(2028, 2, 29), -1) == date(2027, 2, 28)


def test_all_range_starts_at_the_first_month_and_has_no_previous():
    resolved = resolve_range("all", TODAY, date(2019, 5, 17))
    assert resolved["start"] == date(2019, 5, 1)
    assert resolved["end"] == TODAY
    assert resolved["bucket"] == "month"
    assert resolved["previous"] is None


def test_range_keys_and_labels_come_from_the_chip_set():
    assert RANGE_KEYS == ("7d", "30d", "90d", "1y", "all", "custom")
    assert [str(RANGE_LABELS[key]) for key in RANGE_KEYS] == [
        "Last 7 days",
        "30 days",
        "90 days",
        "1 year",
        "All time",
        "Custom",
    ]
    assert RANGE_DAYS == {"7d": 7, "30d": 30, "90d": 90, "1y": 365}
    assert [str(RANGE_COMPARISON_LABELS[key]) for key in ("7d", "30d", "90d", "1y")] == [
        "7 days",
        "30 days",
        "90 days",
        "1 year",
    ]


def test_parse_report_params_reads_iso_dates():
    params = parse_report_params({"from": "2026-03-01", "to": "2026-04-15"})
    assert (params["from"], params["to"]) == (date(2026, 3, 1), date(2026, 4, 15))
    assert parse_report_params({"from": "2026-13-01"})["from"] is None
    assert parse_report_params({"to": "nonsense"})["to"] is None
    assert parse_report_params({}) == {
        "range": "90d",
        "program": "",
        "kind": "strength",
        "metric": "volume",
        "sort": "sets",
        "section": "",
        "from": None,
        "to": None,
    }
    assert parse_report_params({"section": "records"})["section"] == "records"
    assert parse_report_params({"section": "nope"})["section"] == ""


def test_custom_ranges_are_capped_at_the_contract_limit():
    too_long = resolve_range("custom", TODAY, None, date(1990, 1, 1), TODAY)
    assert too_long["key"] == "90d"
    assert too_long["fallback"] == "too_long"
    assert len(too_long["partial"]) == 14

    allowed = resolve_range(
        "custom", TODAY, None, TODAY - timedelta(days=MAX_RANGE_DAYS - 1), TODAY
    )
    assert allowed["key"] == "custom"
    assert len(allowed["partial"]) <= MAX_RANGE_DAYS


def test_filtered_url_carries_the_dates_only_for_a_custom_range():
    custom = parse_report_params(
        {
            "range": "custom",
            "from": "2026-03-01",
            "to": "2026-04-15",
            "program": "Push Day",
            "kind": "bodyweight",
        }
    )
    assert filtered_url("/reports/time/", custom) == (
        "/reports/time/?range=custom&program=Push+Day&kind=bodyweight&from=2026-03-01&to=2026-04-15"
    )

    dated = parse_report_params({"range": "30d", "from": "2026-03-01", "to": "2026-04-15"})
    assert filtered_url("/reports/", dated) == "/reports/?range=30d"

    extra = parse_report_params({"range": "90d", "kind": "strength"})
    assert filtered_url("/reports/records/", extra, {"section": "records"}) == (
        "/reports/records/?range=90d&section=records"
    )


def test_all_range_without_sessions_has_no_start():
    resolved = resolve_range("all", TODAY, None)
    assert resolved["start"] is None
    assert resolved["label"] == "All time"


def test_period_label_names_both_years_when_the_range_crosses_one():
    resolved = resolve_range("1y", date(2026, 1, 5), None)
    assert resolved["label"] == "6 Jan 2025 – 5 Jan 2026"


def test_partial_buckets_mark_the_leading_and_trailing_edges():
    start = date(2026, 1, 7)
    end = date(2026, 2, 3)
    info = partial_buckets(start, end, "week")
    first = info[date(2026, 1, 5)]
    assert first["partial"] is True
    assert first["note"] == "partial week, 5 of 7 days"
    last = info[date(2026, 2, 2)]
    assert last["partial"] is True
    assert last["in_progress"] is True
    assert last["note"] == "in progress"
    assert info[date(2026, 1, 12)]["partial"] is False


def test_partial_buckets_mark_month_ends():
    info = partial_buckets(date(2026, 1, 15), date(2026, 3, 10), "month")
    assert info[date(2026, 1, 1)]["note"] == "partial month, 17 of 31 days"
    assert info[date(2026, 2, 1)]["partial"] is False
    assert info[date(2026, 3, 1)]["in_progress"] is True


def test_partial_buckets_mark_a_week_that_ends_today():
    sunday = date(2026, 12, 6)
    monday = sunday - timedelta(days=6)
    info = partial_buckets(monday, sunday, "week", sunday)
    assert info[monday]["in_progress"] is True
    assert info[monday]["partial"] is True
    assert info[monday]["note"] == "in progress"


def test_partial_buckets_keep_a_closed_window_out_of_the_running_week():
    info = partial_buckets(date(2026, 3, 1), date(2026, 3, 15), "month", date(2026, 3, 20))
    assert info[date(2026, 3, 1)]["in_progress"] is False
    assert info[date(2026, 3, 1)]["note"] == "partial month, 15 of 31 days"


@pytest.mark.django_db
def test_training_load_switches_to_weeks_on_a_long_history(monkeypatch):
    user = make_user()
    exercise = Exercise.objects.create(owner=user, name="Bench")
    days = [date(2026, 1, 5) + timedelta(days=7 * index) for index in range(4)]
    for day in days:
        session = make_session(user, day, volume="1000")
        make_set(session, exercise, volume="1000")
    resolved = {"start": days[0], "end": days[-1], "label": "5 Jan – 26 Jan 2026"}

    monkeypatch.setattr("workouts.reports.TRAINING_LOAD_MAX_BARS", 100)
    daily = _training_load(user, resolved, None)
    assert len(daily["chart"]["bars"]) == 4
    assert daily["chart"]["aria_label"].startswith("Tonnage per training day")

    monkeypatch.setattr("workouts.reports.TRAINING_LOAD_MAX_BARS", 2)
    weekly = _training_load(user, resolved, None)
    assert len(weekly["chart"]["bars"]) == 4
    assert weekly["chart"]["aria_label"].startswith("Tonnage per training week")
    assert all(bar["title"].startswith("Week of ") for bar in weekly["chart"]["bars"])


def test_delta_handles_missing_zero_percentage_and_absolute_values():
    assert delta(10, None) is None
    zero = delta(10, 0)
    assert zero["text"] == "—"
    assert "no value" in zero["aria"]

    up = delta(117, 100, comparison="the previous 12 weeks")
    assert up == {
        "text": "↑ 17%",
        "class": "up",
        "aria": "up 17 percent versus the previous 12 weeks",
    }
    down = delta(96, 100)
    assert down["text"] == "↓ 4%"
    assert down["class"] == "down"
    flat = delta(100, 100)
    assert flat["text"] == "—"

    absolute = delta(3.5, 3.1, absolute=True, suffix="/wk", comparison="the previous 4 weeks")
    assert absolute["text"] == "+0.4/wk"
    assert absolute["class"] == "up"
    negative = delta(2.9, 3.1, absolute=True, suffix="/wk", comparison="the previous 4 weeks")
    assert negative["text"] == "−0.2/wk"


def test_nice_max_uses_the_documented_steps():
    assert nice_max(0) == 1.0
    assert nice_max(-5) == 1.0
    assert nice_max(1) == 1.0
    assert nice_max(0.5) == 0.5
    assert nice_max(18) == 20.0
    assert nice_max(92.4) == 100.0
    assert nice_max(745) == 1000.0


def test_axis_ticks_are_zero_half_and_max():
    ticks = axis_ticks(20, "t")
    assert [tick["label"] for tick in ticks] == ["0t", "10t", "20t"]


def test_axis_ticks_keep_a_small_scale_apart_instead_of_rounding_to_zero():
    ticks = axis_ticks(0.001, "t")
    labels = [tick["label"] for tick in ticks]

    assert labels == ["0t", "0.0005t", "0.001t"]
    assert len(set(labels)) == len(labels)


def test_a_weekly_rate_delta_follows_the_language(settings):
    with translation.override("sv"):
        weekly = delta(0.72, 0.62, absolute=True, suffix=str(PER_WEEK), comparison="fyra veckor")

    assert weekly["text"] == "+0,1/v"
    assert weekly["class"] == "up"
    assert "0,1/v" in weekly["aria"]


def test_bar_chart_marks_partial_bars_and_stays_finite():
    points = [
        {"date": date(2026, 1, 5), "value": 10, "partial": True, "note": "in progress"},
        {"date": date(2026, 1, 12), "value": 0},
        {"date": date(2026, 1, 19), "value": 30},
    ]
    chart = bar_chart(points, unit="t", bucket="week", aria_label="Volume")
    assert chart["kind"] == "bars"
    assert len(chart["bars"]) == 3
    assert chart["bars"][0]["partial"] is True
    assert "in progress" in chart["bars"][0]["title"]
    assert chart["bars"][2]["height"] > 0
    assert chart["aria_label"] == "Volume"
    assert chart["empty"] is False
    for bar in chart["bars"]:
        assert all(isinstance(bar[key], float) for key in ("x", "y", "width", "height"))


def test_daily_bars_do_not_overlap_in_a_long_range():
    points = [{"date": TODAY - timedelta(days=299 - day), "value": 1} for day in range(300)]
    bars = bar_chart(points, bucket="day")["bars"]

    assert len(bars) == 300
    assert all(bar["width"] > 0 for bar in bars)
    for current, following in zip(bars, bars[1:], strict=False):
        assert current["x"] + current["width"] < following["x"]


def test_bar_chart_zero_series_collapses_to_a_one_unit_axis():
    points = [{"date": date(2026, 1, 5), "value": 0}]
    chart = bar_chart(points, unit="t", bucket="week", aria_label="Volume")
    assert chart["empty"] is True
    assert chart["ticks"][-1]["label"] == "1t"
    assert chart["bars"][0]["height"] == 0


def test_line_chart_projects_finite_points_and_labels():
    lines = [
        {"label": "2026", "points": [(1, 1.5), (32, 4.0)]},
        {"label": "2025", "points": [(1, 0.5), (32, 2.0)]},
    ]
    chart = line_chart(lines, x_max=366, x_ticks=[(1, "Jan"), (60, "Mar")], y_unit=" t")
    assert chart["kind"] == "lines"
    assert len(chart["lines"]) == 2
    for line in chart["lines"]:
        for pair in line["points"].split():
            x, y = pair.split(",")
            assert math.isfinite(float(x))
            assert math.isfinite(float(y))


def test_training_streaks_count_consecutive_days_and_hide_stale_current_runs():
    today = date(2026, 3, 10)
    dates = [
        date(2026, 3, 1),
        date(2026, 3, 2),
        date(2026, 3, 3),
        date(2026, 3, 8),
        date(2026, 3, 9),
    ]
    streaks = training_streaks(dates, today)
    assert streaks["longest"] == 3
    assert streaks["current"] == 2
    assert streaks["days"] == 5

    stale = training_streaks([date(2026, 1, 1), date(2026, 1, 2)], today)
    assert stale["longest"] == 2
    assert stale["current"] is None

    assert training_streaks([], today) == {
        "longest": 0,
        "current": None,
        "last": None,
        "days": 0,
    }


def test_record_kinds_come_from_one_dictionary():
    assert RECORD_KINDS == ("strength", "bodyweight")


def make_user(username="report-user"):
    return get_user_model().objects.create_user(username=username, password="x")


def make_session(user, day, name="Session", program="Test", volume="0", sets=1):
    return WorkoutSession.objects.create(
        owner=user,
        session_date=day,
        program=program,
        workout_name=name,
        start_time=timezone.make_aware(datetime.combine(day, time(9, 0))),
        duration_min=60,
        set_count=sets,
        total_volume_kg=Decimal(volume),
    )


def make_set(session, exercise, *, order=1, weight="10", reps=5, volume=None):
    return WorkoutSet.objects.create(
        owner=session.owner,
        session=session,
        exercise=exercise,
        set_order=order,
        weight_kg=Decimal(weight) if weight is not None else None,
        reps=reps,
        set_time=timezone.make_aware(datetime.combine(session.session_date, time(9, order))),
        volume_kg=Decimal(volume if volume is not None else "0"),
    )


@pytest.mark.django_db
def test_session_span_and_dates_are_owner_and_program_scoped():
    user = make_user()
    other = make_user("other")
    make_session(user, date(2026, 1, 5), program="Push")
    make_session(user, date(2026, 2, 5), program="Pull")
    make_session(other, date(2025, 1, 1), program="Push")

    assert session_span(user) == {"first": date(2026, 1, 5), "last": date(2026, 2, 5)}
    assert session_span(user, "Push") == {"first": date(2026, 1, 5), "last": date(2026, 1, 5)}
    assert session_span(user, "Missing") == {"first": None, "last": None}
    assert session_dates(user, date(2026, 1, 1), date(2026, 3, 1)) == [
        date(2026, 1, 5),
        date(2026, 2, 5),
    ]
    assert session_dates(user, None, None, "Pull") == [date(2026, 2, 5)]


@pytest.mark.django_db
def test_series_for_range_chunks_a_long_history_by_calendar_year():
    user = make_user()
    rows = []
    current = date(2016, 1, 5)
    while current <= date(2026, 11, 5):
        rows.append(
            WorkoutSession(
                owner=user,
                session_date=current,
                program="Test",
                workout_name=f"Session {current.isoformat()}",
                start_time=timezone.make_aware(datetime.combine(current, time(9, 0))),
                duration_min=60,
                set_count=1,
                total_volume_kg=Decimal("100"),
            )
        )
        current = shift_months(current, 1)
    WorkoutSession.objects.bulk_create(rows)
    exercise = Exercise.objects.create(owner=user, name="Bench")
    WorkoutSet.objects.bulk_create(
        [
            WorkoutSet(
                owner=user,
                session=session,
                exercise=exercise,
                set_order=1,
                weight_kg=Decimal("10"),
                reps=10,
                set_time=session.start_time,
                volume_kg=Decimal("100"),
            )
            for session in WorkoutSession.objects.filter(owner=user)
        ]
    )

    start = date(2016, 1, 1)
    end = date(2026, 11, 5)
    assert (end - start).days > MAX_RANGE_DAYS
    merged = series_for_range(user, "volume", "month", start, end, False, None)
    buckets = [item["bucket_start"] for item in merged["items"]]
    assert len(buckets) == len(set(buckets))
    assert buckets[0] == "2016-01-01"
    assert buckets[-1] == "2026-11-01"
    assert (
        sum(item["value"] for item in merged["items"])
        == summary_data(user, start, end, None)["volume_kg"]
    )


def make_large_muscle_fixture(user):
    session = make_session(user, date(2026, 3, 1), sets=1100)
    exercises = [Exercise(owner=user, name=f"Exercise {index:04d}") for index in range(1000)]
    Exercise.objects.bulk_create(exercises)
    ExerciseMeta.objects.bulk_create(
        [
            ExerciseMeta(
                owner=user,
                exercise_name=f"Exercise {index:04d}",
                muscle_group=f"Group {index:04d}",
            )
            for index in range(1000)
        ]
    )
    bodyweight = Exercise.objects.create(owner=user, name="Push Up")
    ExerciseMeta.objects.create(owner=user, exercise_name="Push Up", muscle_group="Bodyweight")
    stored = {item.name: item for item in Exercise.objects.filter(owner=user)}
    sets = []
    for index in range(1000):
        sets.append(
            WorkoutSet(
                owner=user,
                session=session,
                exercise=stored[f"Exercise {index:04d}"],
                set_order=index + 1,
                weight_kg=Decimal("10"),
                reps=5,
                set_time=session.start_time,
                volume_kg=Decimal("50"),
                est_1rm_kg=Decimal("11.67"),
            )
        )
    for index in range(100):
        sets.append(
            WorkoutSet(
                owner=user,
                session=session,
                exercise=bodyweight,
                set_order=1001 + index,
                weight_kg=None,
                reps=10,
                set_time=session.start_time,
                volume_kg=Decimal("0"),
            )
        )
    WorkoutSet.objects.bulk_create(sets)


@pytest.mark.django_db
def test_muscle_card_shares_round_against_the_edges():
    user = make_user()
    session = make_session(user, date(2026, 3, 1), sets=3)
    for index, group in enumerate(("Chest", "Back", "Legs")):
        exercise = Exercise.objects.create(owner=user, name=f"Lift {index}")
        ExerciseMeta.objects.create(owner=user, exercise_name=exercise.name, muscle_group=group)
        WorkoutSet.objects.create(
            owner=user,
            session=session,
            exercise=exercise,
            set_order=index + 1,
            weight_kg=Decimal("10"),
            reps=5,
            set_time=session.start_time,
            volume_kg=Decimal("50"),
        )

    card = muscle_totals_card(user, None, None, None)
    shares = [item["share"] for item in card["items"]]
    assert shares == [33, 34, 33]
    assert sum(shares) == 100


@pytest.mark.django_db
def test_muscle_card_lists_every_group_without_folding():
    from workouts.reports import muscle_totals

    user = make_user()
    make_large_muscle_fixture(user)
    rows = muscle_totals(user, None, None, None)
    assert len(rows) == 1001
    assert rows[-1]["key"] == "Bodyweight"
    assert rows[-1]["sets"] == 100

    card = muscle_totals_card(user, None, None, None)
    assert card["items"][0]["key"] == "Bodyweight"
    assert card["items"][0]["sets"] == 100
    assert len(card["items"]) == len(rows)
    assert "folded" not in card["items"][0]
    assert card["total_sets"] == 1100
    assert round(sum(item["width"] for item in card["items"])) == 100
    assert card["items"][0]["share"] == 9
    assert card["items"][-1]["share"] == 0
    assert card["aria_label"].startswith("Share of sets per muscle group")
    assert "Bodyweight 9 percent" in card["aria_label"]


@pytest.mark.django_db
def test_muscle_card_gives_every_group_a_colour_of_its_own():
    user = make_user()
    make_large_muscle_fixture(user)

    card = muscle_totals_card(user, None, None, None)
    colors = [item["color"] for item in card["items"]]
    assert len(colors) == len(set(colors)) == 1001
    assert all(color.startswith("hsl(") and color.endswith(")") for color in colors)
    assert set(colors[0].split("(")[1].split(")")[0].split(", ")[1:]) == {"65%", "45%"}
    assert card["items"][0]["sets"] == 100
    assert card["items"][0]["share"] == 9
    assert round(sum(item["width"] for item in card["items"])) == 100


@pytest.mark.django_db
def test_muscle_totals_count_a_session_once_per_group():
    from workouts.reports import muscle_totals

    user = make_user()
    session = make_session(user, date(2026, 3, 1), sets=2)
    bench = Exercise.objects.create(owner=user, name="Bench")
    fly = Exercise.objects.create(owner=user, name="Fly")
    ExerciseMeta.objects.create(owner=user, exercise_name="Bench", muscle_group="Chest")
    ExerciseMeta.objects.create(owner=user, exercise_name="Fly", muscle_group="Chest")
    make_set(session, bench, order=1, volume="100")
    make_set(session, fly, order=2, volume="50")

    rows = muscle_totals(user, None, None, None)
    assert rows == [{"key": "Chest", "sessions": 1, "sets": 2, "volume_kg": 150.0}]


def test_weekly_card_bars_follow_the_range():
    resolved = resolve_range("7d", TODAY, None)
    assert len(resolved["partial"]) == 2
    assert resolve_range("1y", TODAY, None)["bucket"] == "month"
    assert resolve_range("90d", TODAY, None)["bucket"] == "week"


def test_week_slots_list_every_iso_week_in_the_range_in_order():
    slots = week_slots(TODAY - timedelta(days=89), TODAY)
    assert slots == sorted(set(slots))
    assert all(slot.weekday() == 0 for slot in slots)
    assert slots[0] <= TODAY - timedelta(days=89) < slots[0] + timedelta(days=7)
    assert slots[-1] <= TODAY < slots[-1] + timedelta(days=7)
    assert all(b - a == timedelta(days=7) for a, b in zip(slots, slots[1:], strict=False))


@pytest.mark.django_db
def test_weekly_rate_uses_exact_days_across_two_week_slots():
    user = make_user()
    make_session(user, TODAY - timedelta(days=1))
    make_session(user, TODAY)

    context = build_report(user, {"range": "7d"}, TODAY, section="time")
    weekly = context["weekly"]
    headline = next(card for card in context["kpis"] if card["key"] == "per-week")
    assert weekly["chart"]["slots"] == 2
    assert weekly["per_week"] == headline["value"] == "2.0"


@pytest.mark.django_db
def test_a_week_without_sessions_leaves_a_gap_instead_of_shifting_the_next_bar():
    user = make_user()
    make_session(user, TODAY - timedelta(days=1))
    make_session(user, TODAY - timedelta(days=22))
    context = build_report(user, {"range": "90d"}, TODAY, section="time")
    chart = context["weekly"]["chart"]
    slots = week_slots(TODAY - timedelta(days=89), TODAY)
    bars = chart["bars"]

    assert chart["slots"] == len(bars) == len(slots) == 14
    drawn = [bar for bar in bars if not bar["empty"]]
    assert len(drawn) == 2
    assert [bar["index"] for bar in drawn] == [9, 12]
    assert all(bar["height"] == 0 for bar in bars if bar["empty"])
    first = TODAY - timedelta(days=22)
    second = TODAY - timedelta(days=1)
    first_monday = first - timedelta(days=first.weekday())
    second_monday = second - timedelta(days=second.weekday())
    assert drawn[0]["x"] < drawn[1]["x"]
    slot_width = (720 - 54 - 14) / len(slots)
    assert abs((drawn[1]["x"] - drawn[0]["x"]) - 3 * slot_width) <= 0.02
    assert drawn[0]["title"].startswith(f"Week of {first_monday.day} ")
    assert drawn[1]["title"].startswith(f"Week of {second_monday.day} ")
    assert abs((bars[10]["x"] - drawn[0]["x"]) - slot_width) <= 0.02
    assert abs((bars[11]["x"] - drawn[0]["x"]) - 2 * slot_width) <= 0.02
    assert drawn[1] is bars[12]


@pytest.mark.django_db
def test_record_dates_and_times_use_the_configured_timezone():
    user = make_user()
    session = make_session(user, date(2026, 11, 17), sets=1)
    exercise = Exercise.objects.create(owner=user, name="Bench")
    WorkoutSet.objects.create(
        owner=user,
        session=session,
        exercise=exercise,
        set_order=1,
        weight_kg=Decimal("80"),
        reps=5,
        set_time=datetime(2026, 11, 16, 23, 30, tzinfo=UTC),
        volume_kg=Decimal("400"),
        est_1rm_kg=Decimal("93.33"),
    )

    with timezone.override("Europe/Stockholm"):
        context = build_report(user, {"range": "all"}, date(2026, 11, 20), section="records")
        item = context["best_lifts"]["strength"]["items"][0]
        assert "17 Nov" in item["detail"]
        assert "16 Nov" not in item["detail"]

        drill = build_exercise_report(user, "Bench", {"range": "all"}, date(2026, 11, 20))
        recorded = drill["record_rows"][0]["set_time"]
        assert (recorded.day, recorded.hour, recorded.minute) == (17, 0, 30)

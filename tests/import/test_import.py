from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import override_settings

from parsing import parse_workouts
from workouts import services
from workouts.models import ExerciseMeta, WorkoutSession, WorkoutSet
from workouts.services import EmptyImportError, ImportLimitError, import_workouts_csv

HEADER = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE"


def csv_text(*rows: str) -> str:
    return HEADER + "\n" + "\n".join(rows) + "\n"


FIRST_EXPORT = csv_text(
    "2026-01-05 09:00:00,Push Day #1,54m,Bench Press (Barbell),2,80,5,0,0,8.0",
    "2026-01-05 08:30:00,Push Day #1,54m,Bench Press (Barbell),1,80,5,0,0,7.5",
    "2026-01-05 08:35:00,Push Day #1,54m,Chest Fly,1,,,0,0,",
)

SECOND_EXPORT = csv_text(
    "2026-02-01 07:00:00,Pull Day,1h,Seated Row (Cable),1,60,10,0,0,9.0",
)


@pytest.mark.django_db
def test_import_stores_owner_scoped_rows_and_derived_fields():
    user = get_user_model().objects.create_user(username="alice", password="x")

    result = import_workouts_csv(user, FIRST_EXPORT)

    assert (result.added_sessions, result.added_sets, result.exercises) == (1, 3, 2)
    assert (result.skipped_sessions, result.skipped_sets, result.conflicted) == (0, 0, 0)
    session = WorkoutSession.objects.get(owner=user)
    assert session.program == "Push Day"
    assert session.workout_name == "Push Day #1"
    assert session.set_count == 3
    assert session.total_volume_kg == Decimal("800.00")

    sets = list(WorkoutSet.objects.filter(owner=user).order_by("set_time"))
    assert len(sets) == 3

    weighted = sets[0]
    assert weighted.exercise.name == "Bench Press (Barbell)"
    assert weighted.weight_kg == Decimal("80.00")
    assert weighted.volume_kg == Decimal("400.00")
    assert weighted.rpe == Decimal("7.5")

    bodyweight = sets[1]
    assert bodyweight.exercise.name == "Chest Fly"
    assert bodyweight.weight_kg is None
    assert bodyweight.volume_kg == Decimal("0.00")
    assert bodyweight.est_1rm_kg is None


@pytest.mark.django_db
def test_wall_clock_times_are_read_in_the_configured_zone():
    user = get_user_model().objects.create_user(username="tz", password="x")

    with override_settings(TIME_ZONE="Europe/Stockholm"):
        import_workouts_csv(user, FIRST_EXPORT)

    session = WorkoutSession.objects.get(owner=user)
    assert session.start_time == datetime(2026, 1, 5, 7, 30, tzinfo=UTC)
    assert list(WorkoutSet.objects.filter(owner=user).order_by("set_time"))[0].set_time == datetime(
        2026, 1, 5, 7, 30, tzinfo=UTC
    )


@pytest.mark.django_db
def test_utc_remains_the_default_for_imports():
    user = get_user_model().objects.create_user(username="utc", password="x")

    import_workouts_csv(user, FIRST_EXPORT)

    session = WorkoutSession.objects.get(owner=user)
    assert session.start_time == datetime(2026, 1, 5, 8, 30, tzinfo=UTC)


@pytest.mark.django_db
def test_reimport_after_timezone_change_uses_the_stored_sessions_zone():
    user = get_user_model().objects.create_user(username="tz", password="x")
    original = csv_text("2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8")
    with override_settings(TIME_ZONE="UTC"):
        import_workouts_csv(user, original)
    original_id = WorkoutSet.objects.get(owner=user).id

    export = original + (
        "2026-01-05 08:35:00,Push Day,54m,Bench,2,80,5,0,0,8\n"
        "2026-02-01 07:00:00,Pull Day,1h,Row,1,60,10,0,0,9\n"
    )
    with override_settings(TIME_ZONE="Europe/Stockholm"):
        comparison = services.compare_import(user, parse_workouts(export))
        result = import_workouts_csv(user, export)

    assert (comparison["new_sets"], comparison["skipped_sets"]) == (2, 1)
    assert (result.added_sets, result.skipped_sets, result.conflicted) == (2, 1, 0)
    push = WorkoutSession.objects.get(owner=user, workout_name="Push Day")
    pull = WorkoutSession.objects.get(owner=user, workout_name="Pull Day")
    assert (push.import_time_zone, pull.import_time_zone) == ("UTC", "Europe/Stockholm")
    assert push.sets.get(set_order=1).id == original_id
    assert push.sets.get(set_order=2).set_time == datetime(2026, 1, 5, 8, 35, tzinfo=UTC)
    assert pull.sets.get().set_time == datetime(2026, 2, 1, 6, 0, tzinfo=UTC)


@pytest.mark.django_db
def test_reimport_is_a_no_op_and_preserves_meta_corrections():
    user = get_user_model().objects.create_user(username="bob", password="x")

    import_workouts_csv(user, FIRST_EXPORT)
    ExerciseMeta.objects.filter(owner=user, exercise_name="Chest Fly").update(
        muscle_group="Corrected"
    )
    first_ids = set(WorkoutSession.objects.filter(owner=user).values_list("id", flat=True))

    result = import_workouts_csv(user, FIRST_EXPORT)

    assert (result.added_sessions, result.added_sets) == (0, 0)
    assert (result.skipped_sessions, result.skipped_sets, result.conflicted) == (1, 3, 0)
    assert WorkoutSession.objects.filter(owner=user).count() == 1
    assert WorkoutSet.objects.filter(owner=user).count() == 3
    assert set(WorkoutSession.objects.filter(owner=user).values_list("id", flat=True)) == first_ids
    assert (
        ExerciseMeta.objects.get(owner=user, exercise_name="Chest Fly").muscle_group == "Corrected"
    )

    merge_result = import_workouts_csv(user, SECOND_EXPORT)
    assert (
        ExerciseMeta.objects.get(owner=user, exercise_name="Chest Fly").muscle_group == "Corrected"
    )
    assert (merge_result.added_sessions, merge_result.added_sets) == (1, 1)
    assert WorkoutSession.objects.filter(owner=user).count() == 2
    assert WorkoutSet.objects.filter(owner=user).count() == 4


@pytest.mark.django_db
def test_import_does_not_touch_other_owners():
    alice = get_user_model().objects.create_user(username="alice", password="x")
    bob = get_user_model().objects.create_user(username="bob", password="x")

    import_workouts_csv(alice, FIRST_EXPORT)
    import_workouts_csv(bob, SECOND_EXPORT)
    import_workouts_csv(alice, SECOND_EXPORT)

    assert WorkoutSession.objects.filter(owner=alice).count() == 2
    assert WorkoutSession.objects.filter(owner=bob).count() == 1
    assert WorkoutSet.objects.filter(owner=alice).count() == 4
    assert WorkoutSet.objects.filter(owner=bob).count() == 1
    assert set(
        WorkoutSession.objects.filter(owner=alice).values_list("workout_name", flat=True)
    ) == {"Push Day #1", "Pull Day"}
    assert WorkoutSession.objects.get(owner=bob).workout_name == "Pull Day"


@pytest.mark.django_db
def test_empty_import_does_not_erase_existing_workouts():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)

    with pytest.raises(EmptyImportError):
        import_workouts_csv(user, HEADER + "\n")
    with pytest.raises(EmptyImportError):
        import_workouts_csv(user, csv_text("not-a-date,Push Day,54m,Bench,1,80,5,0,0,8"))

    assert WorkoutSession.objects.filter(owner=user).count() == 1
    assert WorkoutSet.objects.filter(owner=user).count() == 3


@pytest.mark.django_db
def test_out_of_range_weight_can_be_read_back():
    user = get_user_model().objects.create_user(username="alice", password="x")

    import_workouts_csv(
        user,
        csv_text("2026-01-05 08:00:00,Push,54m,Bench,1,1000000,5,0,0,8"),
    )

    workout_set = WorkoutSet.objects.get(owner=user)
    assert workout_set.weight_kg is None
    assert workout_set.volume_kg == Decimal("0.00")
    assert workout_set.est_1rm_kg is None


FRAGMENT = csv_text(
    "2026-01-05 09:10:00,Push Day #1,54m,Bench Press (Barbell),3,85,5,0,0,8.5",
)

CONFLICTING_EXPORT = csv_text(
    "2026-01-05 09:00:00,Push Day #1,54m,Bench Press (Barbell),2,90,5,0,0,8.0",
    "2026-01-05 08:30:00,Push Day #1,54m,Bench Press (Barbell),1,80,5,0,0,7.5",
    "2026-01-05 08:35:00,Push Day #1,54m,Chest Fly,1,,,0,0,",
)


@pytest.mark.django_db
def test_merging_an_older_fragment_keeps_newer_sessions():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, SECOND_EXPORT)

    result = import_workouts_csv(user, FIRST_EXPORT)

    assert (result.added_sessions, result.added_sets) == (1, 3)
    assert WorkoutSession.objects.filter(owner=user).count() == 2
    assert WorkoutSet.objects.filter(owner=user).count() == 4
    latest = WorkoutSession.objects.filter(owner=user).latest("session_date")
    assert latest.session_date == date(2026, 2, 1)


@pytest.mark.django_db
def test_merging_a_fragment_into_a_stored_session_adds_only_missing_sets():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)

    result = import_workouts_csv(user, FRAGMENT)

    assert (result.added_sessions, result.skipped_sessions) == (0, 1)
    assert (result.added_sets, result.skipped_sets) == (1, 0)
    session = WorkoutSession.objects.get(owner=user)
    assert session.set_count == 4
    assert session.total_volume_kg == Decimal("1225.00")
    assert session.start_time == datetime(2026, 1, 5, 8, 30, tzinfo=UTC)


@pytest.mark.django_db
def test_conflicting_set_values_are_skipped_and_counted_as_conflicted():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)

    result = import_workouts_csv(user, CONFLICTING_EXPORT)

    assert (result.added_sets, result.skipped_sets, result.conflicted) == (0, 3, 1)
    bench = WorkoutSet.objects.get(owner=user, exercise__name="Bench Press (Barbell)", set_order=2)
    assert bench.weight_kg == Decimal("80.00")


@pytest.mark.django_db
def test_exact_duplicate_set_rows_in_one_file_store_one_row():
    user = get_user_model().objects.create_user(username="alice", password="x")
    duplicate = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
    )

    result = import_workouts_csv(user, duplicate)

    assert result.added_sets == 1
    assert WorkoutSet.objects.filter(owner=user).count() == 1


@pytest.mark.django_db
def test_renumbering_reserves_source_orders_of_later_rows():
    user = get_user_model().objects.create_user(username="alice", password="x")
    text = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,85,5,0,0,8",
        "2026-01-05 08:30:00,Push Day,54m,Bench,2,85,5,0,0,8",
    )

    result = import_workouts_csv(user, text)

    assert result.added_sets == 3
    assert sorted(WorkoutSet.objects.filter(owner=user).values_list("set_order", flat=True)) == [
        1,
        2,
        3,
    ]
    weights = sorted(WorkoutSet.objects.filter(owner=user).values_list("weight_kg", flat=True))
    assert weights == [Decimal("80.00"), Decimal("85.00"), Decimal("85.00")]
    reimport = import_workouts_csv(user, text)
    assert (reimport.added_sets, reimport.skipped_sets, reimport.conflicted) == (0, 3, 0)


@pytest.mark.django_db
def test_renumbered_set_cannot_claim_a_later_fragments_source_order():
    user = get_user_model().objects.create_user(username="alice", password="x")
    first = "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8"
    collision = "2026-01-05 08:30:00,Push Day,54m,Bench,1,85,5,0,0,8"
    later = "2026-01-05 08:30:00,Push Day,54m,Bench,2,85,5,0,0,8"
    import_workouts_csv(user, csv_text(first, collision))
    original_ids = list(WorkoutSet.objects.filter(owner=user).values_list("id", flat=True))

    fragment = csv_text(later)
    comparison = services.compare_import(user, parse_workouts(fragment))
    assert (comparison["new_sets"], comparison["conflicted"]) == (1, 0)
    result = import_workouts_csv(user, fragment)
    assert (result.added_sets, result.skipped_sets, result.conflicted) == (1, 0, 0)
    sets = WorkoutSet.objects.filter(owner=user).order_by("set_order")
    assert list(sets.values_list("set_order", "source_set_order")) == [(1, None), (2, 1), (3, 2)]
    assert list(sets.values_list("id", flat=True))[:2] == original_ids

    reimport = import_workouts_csv(user, csv_text(first, collision, later))
    assert (reimport.added_sets, reimport.skipped_sets, reimport.conflicted) == (0, 3, 0)


@pytest.mark.django_db
def test_complete_export_adds_a_missing_set_even_when_it_shares_a_source_order():
    user = get_user_model().objects.create_user(username="alice", password="x")
    first = "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8"
    second = "2026-01-05 08:30:00,Push Day,54m,Bench,1,85,5,0,0,8"
    import_workouts_csv(user, csv_text(first))

    complete = csv_text(second, first)
    comparison = services.compare_import(user, parse_workouts(complete))
    result = import_workouts_csv(user, complete)

    assert comparison["new_sets"] == 1
    assert comparison["skipped_sets"] == 1
    assert comparison["conflicted"] == 0
    assert (result.added_sets, result.skipped_sets, result.conflicted) == (1, 1, 0)
    assert WorkoutSet.objects.filter(owner=user).count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("include_second_set", [False, True])
def test_edit_matching_another_sets_values_is_still_a_conflict(include_second_set):
    user = get_user_model().objects.create_user(username="alice", password="x")
    second = "2026-01-05 08:30:00,Push Day,54m,Bench,2,85,5,0,0,8"
    original = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        second,
    )
    import_workouts_csv(user, original)
    rows = ["2026-01-05 08:30:00,Push Day,54m,Bench,1,85,5,0,0,8"]
    if include_second_set:
        rows.append(second)
    edited = csv_text(*rows)

    comparison = services.compare_import(user, parse_workouts(edited))
    assert (comparison["new_sets"], comparison["conflicted"]) == (0, 1)
    result = import_workouts_csv(user, edited)

    assert (result.added_sets, result.skipped_sets, result.conflicted) == (0, len(rows), 1)


@pytest.mark.django_db
def test_compare_import_distinguishes_new_exercises_with_identical_rows():
    user = get_user_model().objects.create_user(username="alice", password="x")
    text = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        "2026-01-05 08:30:00,Push Day,54m,Row,1,80,5,0,0,8",
    )

    comparison = services.compare_import(user, parse_workouts(text))

    assert comparison["new_sets"] == 2


@pytest.mark.django_db
def test_same_timestamp_different_set_order_are_distinct_sets():
    user = get_user_model().objects.create_user(username="alice", password="x")
    text = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        "2026-01-05 08:30:00,Push Day,54m,Bench,2,80,5,0,0,8",
    )

    result = import_workouts_csv(user, text)

    assert result.added_sets == 2
    assert sorted(WorkoutSet.objects.filter(owner=user).values_list("set_order", flat=True)) == [
        1,
        2,
    ]
    reimport = import_workouts_csv(user, text)
    assert (reimport.added_sets, reimport.skipped_sets, reimport.conflicted) == (0, 2, 0)


@pytest.mark.django_db
@pytest.mark.parametrize(("second_weight", "second_volume"), [("90", "450"), ("80.004", "400.02")])
def test_same_key_different_values_in_one_file_are_both_stored_and_reimport_is_clean(
    second_weight, second_volume
):
    user = get_user_model().objects.create_user(username="alice", password="x")
    duplicate = csv_text(
        "2026-01-05 08:30:00,Push Day,54m,Bench,1,80,5,0,0,8",
        f"2026-01-05 08:30:00,Push Day,54m,Bench,1,{second_weight},5,0,0,8",
    )

    result = import_workouts_csv(user, duplicate)
    assert result.added_sets == 2
    sets = WorkoutSet.objects.filter(owner=user).order_by("set_order")
    assert list(sets.values_list("set_order", "volume_kg")) == [
        (1, Decimal("400")),
        (2, Decimal(second_volume)),
    ]

    reimport = import_workouts_csv(user, duplicate)
    assert (reimport.added_sets, reimport.skipped_sets, reimport.conflicted) == (0, 2, 0)


@pytest.mark.django_db
def test_values_are_compared_at_stored_precision():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)
    variant = (
        HEADER
        + "\n"
        + "\n".join(
            row.replace(",80,5,0,0,8.0", ",80.0004,5,0,0,8.0")
            for row in FIRST_EXPORT.splitlines()[1:]
        )
        + "\n"
    )

    result = import_workouts_csv(user, variant)

    assert (result.added_sets, result.skipped_sets, result.conflicted) == (0, 3, 0)


@pytest.mark.django_db
def test_fall_back_hour_set_times_reimport_cleanly():
    user = get_user_model().objects.create_user(username="alice", password="x")
    text = csv_text("2026-10-25 02:30:00,Fall Back,54m,Bench,1,80,5,0,0,8")

    with override_settings(TIME_ZONE="Europe/Stockholm"):
        first = import_workouts_csv(user, text)
        reimport = import_workouts_csv(user, text)

    assert first.added_sets == 1
    assert (reimport.added_sets, reimport.skipped_sets, reimport.conflicted) == (0, 1, 0)


@pytest.mark.django_db
def test_merged_volume_beyond_the_field_limit_is_rejected():
    user = get_user_model().objects.create_user(username="alice", password="x")
    big_first = csv_text("2026-01-05 08:30:00,Push Day,54m,Bench,1,600000,10000,0,0,8")
    big_second = csv_text("2026-01-05 08:40:00,Push Day,54m,Bench,2,600000,10000,0,0,8")
    import_workouts_csv(user, big_first)

    with pytest.raises(ImportLimitError):
        import_workouts_csv(user, big_second)

    assert WorkoutSet.objects.filter(owner=user).count() == 1
    session = WorkoutSession.objects.get(owner=user)
    assert session.set_count == 1


@pytest.mark.django_db
def test_compare_import_chunks_the_exercise_lookup():
    user = get_user_model().objects.create_user(username="alice", password="x")
    rows = [
        f"2026-01-05 {index // 60:02d}:{index % 60:02d}:00,"
        f"Push Day,54m,Exercise {index},1,80,5,0,0,8"
        for index in range(600)
    ]

    comparison = services.compare_import(user, parse_workouts(csv_text(*rows)))

    assert comparison["new_sessions"] == 1
    assert comparison["new_sets"] == 600
    assert comparison["conflicted"] == 0


@pytest.mark.django_db
def test_many_sessions_are_merged_with_chunked_key_loads():
    user = get_user_model().objects.create_user(username="alice", password="x")
    start = date(2026, 1, 1)
    text = (
        HEADER
        + "\n"
        + "\n".join(
            f"{(start + timedelta(days=offset)).isoformat()} 09:00:00,"
            f"Workout {offset},54m,Bench,1,80,5,0,0,8"
            for offset in range(600)
        )
        + "\n"
    )

    result = import_workouts_csv(user, text)
    assert (result.added_sessions, result.added_sets) == (600, 600)

    reimport = import_workouts_csv(user, text)
    assert (reimport.added_sessions, reimport.added_sets, reimport.skipped_sets) == (0, 0, 600)


@pytest.mark.django_db
def test_a_concurrent_integrity_error_retries_and_skips(monkeypatch):
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)
    real = services._merge_once
    calls = 0

    def flaky(user, parsed):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise IntegrityError("UNIQUE constraint failed")
        return real(user, parsed)

    monkeypatch.setattr(services, "_merge_once", flaky)
    result = services.import_workouts(user, parse_workouts(FIRST_EXPORT))

    assert calls == 2
    assert (result.added_sets, result.skipped_sets, result.conflicted) == (0, 3, 0)


@pytest.mark.django_db
def test_duration_min_rises_to_the_longest_imported_duration():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)
    longer = (
        HEADER
        + "\n".join(row.replace("54m", "60m") for row in FIRST_EXPORT.splitlines()[1:])
        + "\n"
    )

    import_workouts_csv(user, longer)

    assert WorkoutSession.objects.get(owner=user).duration_min == 60


@pytest.mark.django_db
def test_a_shorter_duration_never_replaces_a_stored_one():
    user = get_user_model().objects.create_user(username="alice", password="x")
    import_workouts_csv(user, FIRST_EXPORT)
    shorter = (
        HEADER
        + "\n".join(row.replace("54m", "30m") for row in FIRST_EXPORT.splitlines()[1:])
        + "\n"
    )

    import_workouts_csv(user, shorter)

    assert WorkoutSession.objects.get(owner=user).duration_min == 54

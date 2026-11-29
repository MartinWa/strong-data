import json
import os
import threading
import time
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from parsing import parse_workouts
from workouts import pending

HEADER = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps,Distance,Seconds,RPE"
IMPORT_ID = "abcdefghijklmnop"
OTHER_ID = "qrstuvwxyz012345"


def csv_text(*rows: str) -> str:
    return HEADER + "\n" + "\n".join(rows) + "\n"


SAMPLE = csv_text(
    "2026-01-05 09:00:00,Push Day,54m,Bench Press (Barbell),1,80,5,0,0,8.0",
    "2026-01-05 09:05:00,Push Day,54m,Chest Fly,1,,,0,0,",
)


@pytest.fixture(autouse=True)
def pending_root(tmp_path, monkeypatch):
    root = tmp_path / "pending"
    monkeypatch.setenv("STRONG_PENDING_DIR", str(root))
    return root


def test_save_round_trips_the_csv_and_summary(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))

    summary = pending.load_summary(IMPORT_ID)

    assert pending.load_csv(IMPORT_ID) == SAMPLE
    assert summary["total_sets"] == 2
    assert summary["sessions"][0]["workout_name"] == "Push Day"
    assert summary["sample_groups"][0]["exercise_name"] == "Bench Press (Barbell)"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_saved_files_and_directory_are_private(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))

    assert pending_root.stat().st_mode & 0o777 == 0o700
    assert (pending.staged_dir() / f"{IMPORT_ID}.csv").stat().st_mode & 0o777 == 0o600
    assert (pending.staged_dir() / f"{IMPORT_ID}.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "import_id",
    ["../../etc/passwd", "abc/def", "a" * 15, "a" * 65, "", "id with space", "id.with.dot"],
)
def test_invalid_ids_are_rejected(import_id):
    with pytest.raises(ValueError):
        pending.save(import_id, SAMPLE, parse_workouts(SAMPLE))

    assert pending.load_summary(import_id) is None
    assert pending.load_csv(import_id) is None
    pending.discard(import_id)


def test_missing_files_load_as_none(pending_root):
    assert pending.load_summary(IMPORT_ID) is None
    assert pending.load_csv(IMPORT_ID) is None


def test_corrupt_summary_loads_as_none(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    (pending.staged_dir() / f"{IMPORT_ID}.json").write_text("{not json", encoding="utf-8")

    assert pending.load_summary(IMPORT_ID) is None


def test_non_object_summary_loads_as_none(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    (pending.staged_dir() / f"{IMPORT_ID}.json").write_text("5", encoding="utf-8")

    assert pending.load_summary(IMPORT_ID) is None


def test_discard_removes_both_files(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))

    pending.discard(IMPORT_ID)

    assert list(pending.staged_dir().iterdir()) == []
    assert [path.name for path in pending_root.iterdir()] == ["staged"]


def test_purge_stale_removes_only_expired_files(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    pending.save(OTHER_ID, SAMPLE, parse_workouts(SAMPLE))
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    for suffix in ("csv", "json"):
        os.utime(pending.staged_dir() / f"{IMPORT_ID}.{suffix}", (expired, expired))

    assert pending.purge_stale() == 2

    assert sorted(path.name for path in pending.staged_dir().iterdir()) == [
        f"{OTHER_ID}.csv",
        f"{OTHER_ID}.json",
    ]


def test_purge_stale_tolerates_a_missing_directory(pending_root):
    assert pending.purge_stale() == 0

    assert not pending_root.exists()


def test_purge_stale_never_touches_files_the_app_did_not_create(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    pending_root.mkdir(parents=True, exist_ok=True)
    foreign = [
        pending_root / "strong.sqlite3",
        pending_root / "strong.sqlite3-wal",
        pending_root / "strong.sqlite3-shm",
        pending_root / "nightly.backup",
        pending_root / "notes.txt",
        pending_root / "strong-workout-export.csv",
    ]
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    for path in foreign:
        path.write_text("kept\n", encoding="utf-8")
        os.utime(path, (expired, expired))
    for suffix in ("csv", "json"):
        os.utime(pending.staged_dir() / f"{IMPORT_ID}.{suffix}", (expired, expired))

    assert pending.purge_stale() == 2

    assert sorted(path.name for path in pending_root.iterdir()) == sorted(
        [
            "strong.sqlite3",
            "strong.sqlite3-wal",
            "strong.sqlite3-shm",
            "nightly.backup",
            "notes.txt",
            "strong-workout-export.csv",
            "staged",
        ]
    )


def test_an_existing_pending_directory_is_not_chmodded(pending_root, monkeypatch):
    pending_root.mkdir(parents=True)
    chmodded = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode, **kwargs: chmodded.append((self, mode)))

    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))

    assert all(target != pending_root for target, _mode in chmodded)


def test_start_sweeper_is_opt_in(pending_root):
    assert pending.start_sweeper(0) is None
    assert pending.start_sweeper(-1) is None
    assert not pending_root.exists()


def test_start_sweeper_purges_expired_files_on_a_timer(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    for suffix in ("csv", "json"):
        os.utime(pending.staged_dir() / f"{IMPORT_ID}.{suffix}", (expired, expired))

    stop = threading.Event()
    thread = pending.start_sweeper(0.01, stop)

    try:
        assert thread is not None
        assert thread.daemon is True
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and list(pending.staged_dir().iterdir()):
            time.sleep(0.02)

        assert list(pending.staged_dir().iterdir()) == []
    finally:
        stop.set()
        thread.join(5)

    assert not thread.is_alive()


def test_sweep_survives_a_failing_purge(monkeypatch, caplog):
    calls = []

    def explode(ttl_seconds=pending.PENDING_TTL_SECONDS):
        calls.append(ttl_seconds)
        raise PermissionError("synthetic sweep failure")

    monkeypatch.setattr(pending, "purge_stale", explode)
    stop = threading.Event()
    stop.set()

    pending._sweep_forever(60, stop)

    assert calls == [pending.PENDING_TTL_SECONDS]
    assert "Staged upload sweep failed" in caplog.text


def test_purge_pending_command_removes_expired_files_and_reports_them(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    pending.save(OTHER_ID, SAMPLE, parse_workouts(SAMPLE))
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    for suffix in ("csv", "json"):
        os.utime(pending.staged_dir() / f"{IMPORT_ID}.{suffix}", (expired, expired))

    stdout = StringIO()
    call_command("purge_pending", stdout=stdout)

    assert stdout.getvalue().strip() == "Removed 2 stale pending files."
    assert sorted(path.name for path in pending.staged_dir().iterdir()) == [
        f"{OTHER_ID}.csv",
        f"{OTHER_ID}.json",
    ]


def test_purge_pending_command_honours_a_shorter_ttl(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))

    stdout = StringIO()
    call_command("purge_pending", "--ttl", "0", stdout=stdout)

    assert stdout.getvalue().strip() == "Removed 2 stale pending files."
    assert list(pending.staged_dir().iterdir()) == []


def test_purge_pending_command_reports_an_empty_directory(pending_root):
    stdout = StringIO()
    call_command("purge_pending", stdout=stdout)

    assert stdout.getvalue().strip() == "Removed 0 stale pending files."
    assert not pending_root.exists()


def test_summarize_caps_the_sample_and_reports_the_total():
    rows = [
        f"2026-01-05 09:{minute:02d}:00,Push Day,54m,Exercise {minute:02d},1,80,5,0,0,"
        for minute in range(30)
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert summary["sample_set_count"] == pending.SAMPLE_SET_LIMIT
    assert summary["total_sets"] == 30
    assert summary["warning_total"] == 0
    assert summary["warning_rows"] == 0
    assert summary["warning_groups"] == []


def test_summarize_caps_the_sample_across_sessions_and_keeps_the_partial_group():
    rows = []
    for day in ("05", "06"):
        for minute in range(15):
            rows.append(f"2026-02-{day} 09:{minute:02d}:00,Push Day,54m,Bench Press,1,80,5,0,0,8")

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert summary["sample_set_count"] == pending.SAMPLE_SET_LIMIT
    assert [group["set_count"] for group in summary["sample_groups"]] == [15, 5]
    assert [group["hidden_sets"] for group in summary["sample_groups"]] == [0, 10]
    assert [group["session_date"] for group in summary["sample_groups"]] == [
        "2026-02-06",
        "2026-02-05",
    ]


def test_summarize_groups_the_sample_by_exercise_in_first_seen_order():
    rows = [
        "2026-01-05 09:00:00,Push Day,54m,Bench Press,1,80,5,0,0,8",
        "2026-01-05 09:05:00,Push Day,54m,Incline Press,1,60,8,0,0,8",
        "2026-01-05 09:10:00,Push Day,54m,Bench Press,2,80,5,0,0,8",
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert [group["exercise_name"] for group in summary["sample_groups"]] == [
        "Bench Press",
        "Incline Press",
    ]
    assert [group["set_count"] for group in summary["sample_groups"]] == [2, 1]
    assert [item["set_order"] for item in summary["sample_groups"][0]["sets"]] == [1, 2]
    assert [group["starts_session"] for group in summary["sample_groups"]] == [True, False]


def test_summarize_orders_sessions_newest_first_like_the_sessions_page():
    rows = [
        "2026-01-05 09:00:00,Push Day,54m,Bench Press (Barbell),1,80,5,0,0,8",
        "2026-02-10 18:00:00,Pull Day,47m,Barbell Row,1,60,8,0,0,8",
        "2026-01-05 19:00:00,Legs Day,40m,Back Squat,1,100,5,0,0,9",
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert [session["date"] for session in summary["sessions"]] == [
        "2026-02-10",
        "2026-01-05",
        "2026-01-05",
    ]
    assert [session["workout_name"] for session in summary["sessions"]][1:] == [
        "Legs Day",
        "Push Day",
    ]
    assert [group["exercise_name"] for group in summary["sample_groups"]] == [
        "Barbell Row",
        "Back Squat",
        "Bench Press (Barbell)",
    ]
    assert [group["session_date"] for group in summary["sample_groups"]] == [
        "2026-02-10",
        "2026-01-05",
        "2026-01-05",
    ]
    assert [group["starts_session"] for group in summary["sample_groups"]] == [
        True,
        True,
        True,
    ]
    assert summary["sample_set_count"] == 3


def test_summarize_orders_same_date_sessions_by_workout_name_ascending():
    rows = [
        "2026-01-05 18:00:00,Zebra,54m,Bench,1,80,5,0,0,8",
        "2026-01-05 09:00:00,Alpha,54m,Bench,1,80,5,0,0,8",
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert [session["workout_name"] for session in summary["sessions"]] == ["Alpha", "Zebra"]


def test_summarize_keeps_only_the_newest_sessions_in_the_preview_list():
    start = date(2026, 1, 1)
    rows = [
        f"{(start + timedelta(days=offset)).isoformat()} 09:00:00,Push Day,54m,Bench,1,80,5,0,0,8"
        for offset in range(pending.PREVIEW_SESSION_LIMIT + 5)
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert len(summary["sessions"]) == pending.PREVIEW_SESSION_LIMIT == 200
    assert summary["session_total"] == 205
    assert summary["sessions"][0]["date"] == "2026-07-24"
    assert summary["sessions"][-1]["date"] == "2026-01-06"
    assert summary["total_sets"] == 205


def test_summarize_reports_the_true_session_total_under_the_cap():
    rows = ["2026-01-05 09:00:00,Push Day,54m,Bench Press,1,80,5,0,0,8"]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert len(summary["sessions"]) == 1
    assert summary["session_total"] == 1


def test_summarize_groups_warnings_by_cause_with_counts():
    rows = [
        f"2026-01-05 09:{minute:02d}:00,Push Day,54m,Exercise {minute:02d},1,80,5,0,0,{rpe}"
        for minute, rpe in enumerate(["8", "8", "99", "8", "2"])
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert summary["warning_total"] == 2
    assert summary["warning_rows"] == 2
    assert [group["message"] for group in summary["warning_groups"]] == [
        "invalid RPE; stored as null"
    ]
    assert summary["warning_groups"][0]["count"] == 2
    assert summary["warning_groups"][0]["rows"] == [4, 6]
    assert summary["warning_groups"][0]["hidden_rows"] == 0


def test_summarize_counts_affected_rows_separately_from_warning_messages():
    rows = ["2026-01-05 09:00:00,Push Day,54m,Bench Press,1,abc,5,0,0,99"]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))

    assert summary["warning_total"] == 2
    assert summary["warning_rows"] == 1
    assert [group["message"] for group in summary["warning_groups"]] == [
        "invalid RPE; stored as null",
        "invalid weight; stored as null",
    ]
    assert [group["count"] for group in summary["warning_groups"]] == [1, 1]


def test_stash_round_trip_and_rejects_invalid_ids(pending_root):
    payload = {"session": {"workout_name": "Push Day"}, "sets": []}

    assert pending.save_stash(IMPORT_ID, payload)
    assert pending.load_stash(IMPORT_ID) == payload
    assert pending.load_stash("../../etc/passwd") is None
    assert pending.load_stash("a" * 15) is None

    pending.discard_stash(IMPORT_ID)
    assert pending.load_stash(IMPORT_ID) is None


def test_stash_refuses_oversized_payloads(pending_root, monkeypatch):
    monkeypatch.setattr(pending, "STASH_MAX_BYTES", 10)

    assert not pending.save_stash(IMPORT_ID, {"data": "x" * 100})
    assert pending.load_stash(IMPORT_ID) is None


def test_corrupt_stash_loads_as_none(pending_root):
    pending.save_stash(IMPORT_ID, {"sets": []})
    (pending.undo_dir() / f"{IMPORT_ID}.json").write_text("{not json", encoding="utf-8")

    assert pending.load_stash(IMPORT_ID) is None


def test_purge_stale_keeps_fresh_undo_stashes_while_expiring_pending_files(pending_root):
    pending.save(IMPORT_ID, SAMPLE, parse_workouts(SAMPLE))
    pending.save_stash(OTHER_ID, {"sets": []})
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    for suffix in ("csv", "json"):
        os.utime(pending.staged_dir() / f"{IMPORT_ID}.{suffix}", (expired, expired))

    assert pending.purge_stale() == 2

    assert pending.load_stash(OTHER_ID) == {"sets": []}


def test_purge_stale_expires_undo_stashes_with_their_own_ttl(pending_root):
    pending.save_stash(IMPORT_ID, {"sets": []})
    pending.save_stash(OTHER_ID, {"sets": []})
    expired = time.time() - pending.UNDO_TTL_SECONDS - 60
    stale_path = pending.undo_dir() / f"{IMPORT_ID}.json"
    os.utime(stale_path, (expired, expired))

    assert not pending.stash_available(IMPORT_ID)
    assert pending.load_stash(IMPORT_ID) is None
    assert stale_path.exists()

    assert pending.purge_stale() == 1

    assert not stale_path.exists()
    assert pending.load_stash(OTHER_ID) == {"sets": []}


def test_summarize_counts_every_warning_but_caps_the_listed_lines():
    rows = [
        f"2026-01-05 09:{minute:02d}:00,Push Day,54m,Exercise {minute:02d},1,80,5,0,0,99"
        for minute in range(30)
    ]

    summary = pending.summarize(parse_workouts(csv_text(*rows)))
    group = summary["warning_groups"][0]

    assert summary["warning_total"] == 30
    assert summary["warning_rows"] == 30
    assert group["count"] == 30
    assert len(group["rows"]) == pending.WARNING_ROW_LIMIT
    assert group["rows"][0] == 2
    assert group["hidden_rows"] == 30 - pending.WARNING_ROW_LIMIT


LEGACY_CSV = "Date,Workout Name,Duration,Exercise Name,Set Order,Weight,Reps\n"
LEGACY_SUMMARY = json.dumps(pending.summarize(parse_workouts(csv_text())))


def write_legacy_pair(root, stem):
    (root / f"{stem}.csv").write_text(LEGACY_CSV, encoding="utf-8")
    (root / f"{stem}.json").write_text(LEGACY_SUMMARY, encoding="utf-8")


def test_legacy_staged_files_are_moved_into_the_staged_directory(pending_root):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)

    assert pending.migrate_legacy_staging() == 2

    assert sorted(path.name for path in pending_root.iterdir()) == ["staged"]
    assert (pending.staged_dir() / f"{IMPORT_ID}.csv").is_file()
    assert (pending.staged_dir() / f"{IMPORT_ID}.json").is_file()


def test_an_operator_export_with_a_sidecar_is_not_adopted(pending_root):
    pending_root.mkdir(parents=True)
    stem = "strong-workout-export"
    (pending_root / f"{stem}.csv").write_text(LEGACY_CSV, encoding="utf-8")
    (pending_root / f"{stem}.json").write_text('{"exported_at": "2026-01-05"}', encoding="utf-8")

    assert pending.migrate_legacy_staging() == 0

    assert sorted(path.name for path in pending_root.iterdir()) == [
        f"{stem}.csv",
        f"{stem}.json",
    ]


def test_a_pair_without_the_export_header_is_not_adopted(pending_root):
    pending_root.mkdir(parents=True)
    (pending_root / f"{IMPORT_ID}.csv").write_text("note,value\n", encoding="utf-8")
    (pending_root / f"{IMPORT_ID}.json").write_text(LEGACY_SUMMARY, encoding="utf-8")

    assert pending.migrate_legacy_staging() == 0

    assert (pending_root / f"{IMPORT_ID}.csv").is_file()


@pytest.mark.parametrize(
    "header",
    [
        '"Date","Workout Name","Duration","Exercise Name","Set Order","Weight","Reps"\n',
        "Reps,Weight,Set Order,Exercise Name,Workout Name,Date\n",
    ],
)
def test_a_header_the_importer_accepts_is_adopted(pending_root, header):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    (pending_root / f"{IMPORT_ID}.csv").write_text(header, encoding="utf-8")

    assert pending.migrate_legacy_staging() == 2

    assert (pending.staged_dir() / f"{IMPORT_ID}.csv").is_file()


def test_a_header_missing_a_required_column_is_not_adopted(pending_root):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    (pending_root / f"{IMPORT_ID}.csv").write_text(
        "Date,Workout Name,Duration,Exercise Name,Set Order,Weight\n", encoding="utf-8"
    )

    assert pending.migrate_legacy_staging() == 0

    assert (pending_root / f"{IMPORT_ID}.csv").is_file()


def test_a_partial_summary_is_not_adopted(pending_root):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    (pending_root / f"{IMPORT_ID}.json").write_text(
        '{"sessions": [], "session_total": 0, "exercises": [], "total_sets": 0}',
        encoding="utf-8",
    )

    assert pending.migrate_legacy_staging() == 0

    assert sorted(path.name for path in pending_root.iterdir()) == [
        f"{IMPORT_ID}.csv",
        f"{IMPORT_ID}.json",
    ]


def test_a_summary_that_is_not_an_object_is_not_adopted(pending_root):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    (pending_root / f"{IMPORT_ID}.json").write_text("[]", encoding="utf-8")

    assert pending.migrate_legacy_staging() == 0

    assert (pending_root / f"{IMPORT_ID}.csv").is_file()


def test_an_oversized_sidecar_is_not_adopted(pending_root, monkeypatch):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    monkeypatch.setattr(pending, "SUMMARY_MAX_BYTES", 8)

    assert pending.migrate_legacy_staging() == 0

    assert (pending_root / f"{IMPORT_ID}.csv").is_file()


def test_an_unreadable_export_header_does_not_escape_the_migration(pending_root):
    pending_root.mkdir(parents=True)
    write_legacy_pair(pending_root, IMPORT_ID)
    (pending_root / f"{IMPORT_ID}.csv").write_bytes(
        "Date,Workout Name,Caf\xe9,Duration\n".encode("latin-1")
    )

    assert pending.migrate_legacy_staging() == 0

    assert (pending_root / f"{IMPORT_ID}.csv").is_file()


def test_a_single_look_alike_file_at_the_root_is_not_migrated(pending_root):
    pending_root.mkdir(parents=True)
    lone = pending_root / f"{IMPORT_ID}.csv"
    lone.write_text("Date,Workout Name\n", encoding="utf-8")

    assert pending.migrate_legacy_staging() == 0

    assert lone.is_file()


def test_a_migrated_legacy_file_expires_with_the_rest(pending_root):
    pending_root.mkdir(parents=True)
    expired = time.time() - pending.PENDING_TTL_SECONDS - 60
    write_legacy_pair(pending_root, IMPORT_ID)
    for suffix in ("csv", "json"):
        os.utime(pending_root / f"{IMPORT_ID}.{suffix}", (expired, expired))

    assert pending.purge_stale() == 2

    assert list(pending.staged_dir().iterdir()) == []


def test_migration_leaves_unrelated_files_at_the_root(pending_root):
    pending_root.mkdir(parents=True)
    unrelated = pending_root / "strong-workout-export.csv"
    unrelated.write_text("Date,Workout Name\n", encoding="utf-8")

    assert pending.migrate_legacy_staging() == 0

    assert unrelated.is_file()

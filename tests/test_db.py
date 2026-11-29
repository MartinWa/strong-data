import pytest
from django.db import connection
from django.db.backends.sqlite3.base import DatabaseWrapper

from strong_data.db import use_sqlite_wal


class MemoryConnection:
    vendor = "sqlite"
    settings_dict = {"NAME": ":memory:"}

    def cursor(self):
        raise AssertionError("an in-memory database has no journal to convert")


class PostgresConnection:
    vendor = "postgresql"
    settings_dict = {"NAME": "app"}

    def cursor(self):
        raise AssertionError("only SQLite connections are touched")


def test_wal_is_skipped_for_in_memory_databases():
    use_sqlite_wal(None, MemoryConnection())


def test_wal_is_skipped_for_other_vendors():
    use_sqlite_wal(None, PostgresConnection())


@pytest.mark.django_db
def test_the_test_database_still_serves_queries():
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")

        assert cursor.fetchone() == (1,)


@pytest.mark.django_db
def test_the_test_database_is_recognised_as_in_memory():
    assert connection.is_in_memory_db()


def test_wal_is_enabled_for_a_file_database(tmp_path, db):
    settings_dict = {
        **connection.settings_dict,
        "NAME": str(tmp_path / "wal.sqlite3"),
        "TEST": {"NAME": None},
    }
    file_connection = DatabaseWrapper(settings_dict, alias="wal-check")
    try:
        file_connection.ensure_connection()
        use_sqlite_wal(None, file_connection)
        with file_connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode")

            assert cursor.fetchone()[0].lower() == "wal"
    finally:
        file_connection.close()

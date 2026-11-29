from django.db.backends.sqlite3.creation import DatabaseCreation


def use_sqlite_wal(sender, connection, **kwargs):
    if connection.vendor != "sqlite":
        return
    if DatabaseCreation.is_in_memory_db(connection.settings_dict["NAME"]):
        return
    with connection.cursor() as cursor:
        cursor.execute("PRAGMA journal_mode=WAL")

"""Enable WAL mode so concurrent readers/writers do not block each other.

SQLite's default rollback journal serializes every writer against every
reader. During a long sync the worker writes in batches while the browser
polls job status; under contention requests hit "database is locked".
WAL lets readers proceed while a writer commits, which removes the
contention for this workload.
"""

from django.db.backends.signals import connection_created
from django.dispatch import receiver


@receiver(connection_created)
def enable_sqlite_wal(sender, connection, **kwargs):
    if connection.vendor != "sqlite":
        return
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()
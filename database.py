"""Keep local SQLite support and use Postgres for hosted persistence."""
import os
import sqlite3
from contextlib import closing, contextmanager


class Queries:
    def __init__(self, cursor, postgres):
        self.cursor = cursor
        self.postgres = postgres

    def sql(self, statement):
        return statement.replace('?', '%s') if self.postgres else statement

    def execute(self, statement, parameters=()):
        self.cursor.execute(self.sql(statement), parameters)
        return self.cursor

    def executemany(self, statement, parameters):
        self.cursor.executemany(self.sql(statement), parameters)


@contextmanager
def connect(path, *, lock):
    url = os.environ.get('DATABASE_URL')
    if url:
        import psycopg
        with psycopg.connect(url, connect_timeout=12, prepare_threshold=None) as connection, connection.cursor() as cursor:
            db = Queries(cursor, postgres=True)
            db.execute('SELECT pg_advisory_xact_lock(?)', (lock,))
            yield db
    else:
        with closing(sqlite3.connect(path, timeout=30)) as connection, connection, closing(connection.cursor()) as cursor:
            yield Queries(cursor, postgres=False)

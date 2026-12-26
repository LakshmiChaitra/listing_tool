"""One local database for research jobs, known directories and API usage."""
from contextlib import contextmanager
from pathlib import Path

from listingfinder.paths import ROOT
from listingfinder.database import connect as database_connect

DATABASE = ROOT / 'research.sqlite3'
TABLES = (
    '''CREATE TABLE IF NOT EXISTS api_usage (month TEXT, provider TEXT, requests INTEGER, billed INTEGER,
        last_success TEXT, PRIMARY KEY (month, provider))''',
    'CREATE TABLE IF NOT EXISTS api_errors (at TEXT, provider TEXT, status TEXT)',
    '''CREATE TABLE IF NOT EXISTS directories (domain TEXT, kind TEXT, record TEXT, status TEXT, quality INTEGER,
        checked TEXT, first_seen TEXT, PRIMARY KEY (domain, kind))''',
    'CREATE TABLE IF NOT EXISTS directory_checks (domain TEXT, kind TEXT, checked TEXT, status TEXT, reason TEXT)',
    'CREATE INDEX IF NOT EXISTS directory_checks_domain ON directory_checks (domain, kind)',
    'CREATE TABLE IF NOT EXISTS directory_queries (domain TEXT, kind TEXT, query TEXT, PRIMARY KEY (domain, kind, query))',
    'CREATE TABLE IF NOT EXISTS search_pages (id TEXT PRIMARY KEY, saved TEXT, page TEXT)',
    'CREATE TABLE IF NOT EXISTS research_runs (id TEXT PRIMARY KEY, updated TEXT, title TEXT, summary TEXT, state TEXT)',
)
_ready = set()


@contextmanager
def connect():
    with database_connect(DATABASE, lock=724053) as db:
        if str(DATABASE) not in _ready or not db.postgres and not Path(DATABASE).stat().st_size:
            for statement in TABLES:
                db.execute(statement)
            _ready.add(str(DATABASE))
        yield db


def integrity():
    """Return True when the local database file is sound."""
    with connect() as db:
        return db.postgres or db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'

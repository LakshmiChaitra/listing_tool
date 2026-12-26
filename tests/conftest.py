import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from fake_web import FakeWeb, install


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    import authority
    import discovery
    import server
    monkeypatch.setattr(discovery, 'PAUSE_SECONDS', 0.01)
    monkeypatch.setattr(server, 'EXPORT_HISTORY', tmp_path / 'history.sqlite3')
    monkeypatch.setattr(authority, 'DATABASE', tmp_path / 'authority.sqlite3')
    for name in ('SEARCH_BUDGET', 'PAGE_BUDGET', 'MAX_SECONDS', 'BRAVE_API_KEY', 'OPENAI_API_KEY'):
        monkeypatch.delenv('LISTINGFINDER_' + name, raising=False)
    monkeypatch.delenv('MOZ_API_TOKEN', raising=False)
    monkeypatch.setattr(server, 'moz_settings', lambda: ('', '50'))


@pytest.fixture
def web():
    return FakeWeb()


@pytest.fixture
def use(web):
    active = []

    def start(*providers):
        active.extend(install(web, providers))
    yield start
    for item in active:
        item.stop()

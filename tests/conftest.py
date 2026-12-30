import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from fake_web import FakeWeb, install


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    from listingfinder import ai_discovery
    from listingfinder import authority
    from listingfinder import discovery
    from listingfinder import public_web
    from listingfinder import search_provider
    from listingfinder import server
    from listingfinder import storage
    from listingfinder import usage
    monkeypatch.setattr(discovery, 'PAUSE_SECONDS', 0.01)
    monkeypatch.setattr(server, 'EXPORT_HISTORY', tmp_path / 'history.sqlite3')
    monkeypatch.setattr(authority, 'DATABASE', tmp_path / 'authority.sqlite3')
    monkeypatch.setattr(storage, 'DATABASE', tmp_path / 'research.sqlite3')
    monkeypatch.setattr(public_web, 'HOST_INTERVAL', 0)
    monkeypatch.setattr(usage, '_month', {})
    monkeypatch.setattr(server, 'test_limit', server.TestLimit())
    search_provider.cache.clear()
    ai_discovery._answers.clear()
    public_web.recent_pages.clear()
    for name in ('SEARCH_BUDGET', 'PAGE_BUDGET', 'MAX_SECONDS', 'BRAVE_API_KEY', 'OPENAI_API_KEY', 'MONTHLY_REQUESTS', 'BRAVE_PRICE_PER_1000',
                 'SATURATION_SEARCHES', 'PUBLIC_RUN_REQUESTS', 'BRAVE_REQUESTS_PER_SECOND', 'SERPER_API_KEY', 'SERPER_CREDITS', 'SERPER_PRICE_PER_1000',
                 'SERPER_RESULTS', 'SERPER_CACHE_HOURS', 'SERPER_REQUESTS_PER_SECOND', 'REQUIRE_USER_KEY'):
        monkeypatch.delenv('LISTINGFINDER_' + name, raising=False)
    monkeypatch.delenv('MOZ_API_TOKEN', raising=False)
    monkeypatch.setattr(server, 'moz_settings', lambda: ('', '50'))
    monkeypatch.setattr(authority, 'moz_settings', lambda: ('', '50'))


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

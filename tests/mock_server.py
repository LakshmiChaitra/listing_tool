"""Serve the real app on an offline fake web, for browser tests: python tests/mock_server.py PORT DATA_FOLDER"""
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[1]), str(Path(__file__).parent)]
from listingfinder import authority
from listingfinder import server
from listingfinder import storage
from fake_web import FakeSearch, FakeWeb, install, publishers

port, folder = int(sys.argv[1]), Path(sys.argv[2])
folder.mkdir(parents=True, exist_ok=True)
server.EXPORT_HISTORY, authority.DATABASE = folder / 'history.sqlite3', folder / 'authority.sqlite3'
storage.DATABASE = folder / 'research.sqlite3'
web = FakeWeb()
urls = publishers(web, 140, extra='Free business listing. Premium listing from $20.')
web.pages['https://blocked-directory.com/add-business'] = 403
web.pages['https://unclear-directory.com/add-business'] = web.pages[urls[0]].replace('Free business listing.', '')
search = FakeSearch(['https://blocked-directory.com/add-business', 'https://unclear-directory.com/add-business', *urls])
fetch = web.fetch
web.fetch = lambda url, **options: (time.sleep(0.15), fetch(url, **options))[1]
install(web, [search])
authority_rows = [authority.record(url, 'Homepage', (40, 35, 2), 'Mock metrics', '2026-12-20', 'https://example.com/') for url in urls[:30]]
with authority.connect() as db:
    authority._store(db, authority_rows)
server.app.run(host='127.0.0.1', port=port, threaded=True)

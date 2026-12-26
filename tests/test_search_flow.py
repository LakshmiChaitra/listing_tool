import io
import json

from concurrent.futures import Future

import openpyxl
import pytest
from requests import RequestException

from listingfinder import public_web
from listingfinder import server
from listingfinder.brief import Brief
from listingfinder.discovery import DiscoveryRun
from fake_web import FakeSearch, listing_page, publishers
from listingfinder.search_provider import QUOTA

NO_CATALOG = {'url': 'https://client-site.com', 'industry': 'General Business', 'regions': ['Global'], 'pricing': 'free'}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, 'reviewed_rows', lambda *args, **kwargs: [])
    return server.app.test_client()


def stream(client, **body):
    public_web.recent_pages.clear()
    response = client.post('/search?stream=1', json=NO_CATALOG | body)
    assert response.status_code == 200, response.json
    return [json.loads(line) for line in response.data.decode().splitlines()]


def test_browser_path_returns_100_unique_verified_listings(client, web, use):
    search = FakeSearch(publishers(web, 130))
    use(search)
    events = stream(client, target=100)
    done = events[-1]
    assert done['stage'] == 'complete' and done['stop_reason'] == 'target'
    assert done['verified'] >= 100
    assert len({row['Website'] for row in done['rows']}) == len(done['rows']) == done['verified']
    assert all(row['Verification'] == 'Live verified' and row['Evidence URL'] for row in done['rows'])
    assert max(page for _, _, page in search.requests) >= 5
    assert sum(bool(event.get('rows')) for event in events[:-1]) >= 2


def test_stops_below_target_with_a_reason(client, web, use):
    urls = publishers(web, 12)
    web.pages['https://unclear.com/add-business'] = listing_page(extra='')
    web.pages['https://blocked.com/add-business'] = 403
    use(FakeSearch([*urls, 'https://unclear.com/add-business', 'https://blocked.com/add-business']))
    done = stream(client, target=50)[-1]
    assert (done['verified'], done['pending'], done['stop_reason']) == (12, 2, 'saturated')
    assert done['message'].startswith('12 of 50 live-verified free listings found.')
    assert '2 more candidates need review.' in done['message']
    assert {row['Outcome'] for row in done['pending_rows']} == {'Needs review', 'Blocked to automated checks'}
    assert {row['Verification'] for row in done['pending_rows']} == {'Eligible, submission needs review', 'Access blocked'}


def test_call_budget_ends_the_run_and_find_more_keeps_results(client, web, use, monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_SEARCH_BUDGET', '2')
    use(FakeSearch(publishers(web, 60), per_page=10))
    first = stream(client, target=50)[-1]
    assert first['stop_reason'] == 'searches' and first['provider_calls'] <= 2 and first['can_continue']
    monkeypatch.setenv('LISTINGFINDER_SEARCH_BUDGET', '30')
    more = stream(client, continue_run=first['run_id'], target=50)[-1]
    assert more['verified'] >= 50 and more['stop_reason'] == 'target'
    assert {row['listing_key'] for row in first['rows']} <= {row['listing_key'] for row in more['rows']}
    assert more['run_id'] == first['run_id']


def test_expired_run_and_bad_target_are_rejected(client, use):
    use(FakeSearch())
    assert client.post('/search', json=NO_CATALOG | {'continue_run': 'gone'}).status_code == 410
    for target in (75, True, '50'):
        assert client.post('/search', json=NO_CATALOG | {'target': target}).status_code == 400


def test_a_running_search_cannot_be_continued_twice(client, web, use):
    use(FakeSearch(publishers(web, 5)))
    run_id = stream(client)[-1]['run_id']
    job = server.jobs.get(run_id)
    job.active = True
    assert client.post('/search', json=NO_CATALOG | {'continue_run': run_id}).status_code == 409
    job.active = False
    assert client.post('/search', json=NO_CATALOG | {'continue_run': run_id}).status_code == 200


def test_research_continues_when_the_browser_leaves(client, web, use):
    use(FakeSearch(publishers(web, 60)))
    response = client.post('/search?stream=1', json=NO_CATALOG, buffered=False)
    run_id = json.loads(next(iter(response.response)))['run_id']
    response.close()
    again = client.get(f'/runs/{run_id}/stream').data.decode().splitlines()
    done = json.loads(again[-1])
    assert done['stop_reason'] == 'target' and done['verified'] >= 50


def test_quota_falls_back_and_keeps_going(client, web, use):
    paid = FakeSearch(status=QUOTA)
    paid.name = 'Paid search'
    use(paid, FakeSearch(publishers(web, 8)))
    done = stream(client)[-1]
    assert done['verified'] == 8
    assert 'Paid search: quota reached. Continued with Mock search.' in done['notice']


def test_all_providers_down_still_returns_catalog(web, use):
    use(FakeSearch(status='error'))
    done = stream(server.app.test_client(), regions=['India'])[-1]
    assert done['stop_reason'] == 'provider'
    assert done['verified'] == 0 and all(row['Verification'] == 'Previously verified' for row in done['rows'])


def test_a_short_outage_does_not_end_the_search(client, web, use):
    search = FakeSearch(publishers(web, 60), status='timeout')
    working = search.search

    def recovers(*args):
        if len(search.requests) >= 6:
            search.status = None
        return working(*args)
    search.search = recovers
    use(search)
    done = stream(client)[-1]
    assert done['stop_reason'] == 'target' and done['failed_queries'] >= 4


def test_failed_roundup_is_read_again(web, use):
    use()
    run = DiscoveryRun(Brief(['Global']), listing_key=server.listing_key, providers=[])
    item = run.roundup_queue.pop()
    run.receive('roundup', item, failed(), [])
    assert run.roundup_queue.pop() is item
    run.receive('roundup', item, failed(), [])
    assert item not in run.roundup_queue


def failed():
    future = Future()
    future.set_exception(RequestException('offline'))
    return future


def test_exclusions_apply_before_and_after_redirects(client, web, use):
    urls = publishers(web, 4)
    web.redirects['https://alias.com/add-business'] = urls[1]
    web.redirects['https://second-alias.com/add-business'] = urls[2]
    use(FakeSearch(['https://alias.com/add-business', *urls, 'https://second-alias.com/add-business']))
    done = stream(client, existing_sites=['directory000.com', 'directory001.com'])[-1]
    assert {row['Website'] for row in done['rows']} == {'directory002.com', 'directory003.com'}
    assert web.reads.count(urls[0]) == 0


def test_import_then_export_twice(client, web, use):
    use(FakeSearch(publishers(web, 3)))
    upload = client.post('/existing-site-import', data={'file': (excel(['https://directory000.com']), 'have.xlsx')})
    sites = client.post('/existing-sites', json={'hosts': upload.json['hosts']}).json['domains']
    done = stream(client, existing_sites=sites)[-1]
    assert len(done['rows']) == 2 and not any(row['downloaded'] for row in done['rows'])
    imported = client.post('/import', json={'rows': done['rows'], 'csv': 'url,da,pa,spam score,metric provider,metric date\n'
                           'https://directory001.com/add-business,45,30,2,Example tool,2026-12-20\n'}).json['rows']
    scored = next(row for row in imported if row['Website'] == 'directory001.com')
    assert (scored['DA'], scored['Metric provider'], scored['Review status']) == (45, 'Example tool', 'Pending')
    report = client.post('/export', json={'rows': imported})
    assert report.headers['X-Exported-Count'] == '1'
    book = openpyxl.load_workbook(io.BytesIO(report.data))
    assert book.sheetnames == ['Sheet1', 'Sheet2', 'Authority metrics', 'Verification', 'Pending', 'Rejected']
    assert [cell.value for cell in book['Sheet1'][1]] == [
        'Date', 'URL', 'Submission Type', 'Submission URL', 'DA', 'PA', 'SS', 'Submission Status', 'Remarks', 'Link type']
    assert not {'Verification', 'Match reason', 'Locations served'} & {cell.value for cell in book['Pending'][1]}
    assert client.post('/export', json={'rows': imported}).status_code == 409
    assert sum(client.post('/report-status', json={'rows': imported}).json['downloaded']) == 1


def excel(values):
    book = openpyxl.Workbook()
    for value in values:
        book.active.append([value])
    data = io.BytesIO()
    book.save(data)
    data.seek(0)
    return data


def test_search_again_rechecks_earlier_finds(client, web, use):
    search = FakeSearch(publishers(web, 4))
    use(search)
    stream(client)
    search.urls = search.urls[:1]
    web.pages['https://directory003.com/add-business'] = 404
    done = stream(client)[-1]
    assert done['verified'] == 3
    gone = next(row for row in done['rejected_rows'] if row['Website'] == 'directory003.com')
    assert gone['Reason'].startswith('Verified on ') and '404' in gone['Reason']


def test_recheck_uses_the_homepage_when_terms_are_there(client, web, use):
    web.pages['https://directory.com/'] = (
        '<title>Global business directory</title><p>Free business listing. Businesses from around the world.</p>'
        '<a href="/login">Add your business</a>')
    web.pages['https://directory.com/login'] = '<form>Log in<input type="password"></form>'
    search = FakeSearch(['https://directory.com/'])
    use(search)
    assert stream(client)[-1]['rows'][0]['Submission URL'] == 'https://directory.com/login'
    search.urls = []
    done = stream(client)[-1]
    assert done['verified'] == 1


@pytest.mark.parametrize('kind', json.loads((server.DATA / 'submission_types.json').read_text(encoding='utf-8')))
def test_every_submission_type_runs(client, use, kind):
    use(FakeSearch())
    assert stream(client, submission_type=kind)[-1]['total_queries'] >= 4


def test_ai_discovery_works_alone_and_uses_the_same_checks(client, web, use, monkeypatch):
    from listingfinder import discovery
    use()
    urls = publishers(web, 3)
    web.pages['https://paid.com/add-business'] = listing_page('Paid membership required.')
    monkeypatch.setattr(discovery, 'ai_search_enabled', lambda: True)
    monkeypatch.setattr(discovery, 'ai_listing_urls',
                        lambda *args, deeper, known_sites: () if deeper else (*urls, 'https://paid.com/add-business'))
    done = stream(client)[-1]
    assert done['verified'] == 3 and done['provider_calls'] == 2
    assert 'Price does not fit' in {page['Outcome'] for page in done['checked_pages']}

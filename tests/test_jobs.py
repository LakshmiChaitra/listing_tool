"""Background research, controls, competitors, exports and options."""
import csv
import io
import json
import time

import openpyxl
import pytest

from listingfinder import jobs
from listingfinder import public_web
from listingfinder import server
from listingfinder.exports import complete_report
from fake_web import FakeSearch, listing_page, publishers

BASIC = {'industry': 'General Business', 'regions': ['Global'], 'mode': 'quick'}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, 'reviewed_rows', lambda *args, **kwargs: [])
    return server.app.test_client()


def research(client, **body):
    public_web.recent_pages.clear()
    response = client.post('/search?stream=1', json=BASIC | body)
    assert response.status_code == 200, response.json
    return json.loads(response.data.decode().splitlines()[-1])


def slow(web, delay=0.05):
    fetch = web.fetch
    web.fetch = lambda url, **options: (time.sleep(delay), fetch(url, **options))[1]


def begin(client, **body):
    """Start a run and leave it going, as a browser that goes away would."""
    response = client.post('/search?stream=1', json=BASIC | body, buffered=False)
    run_id = json.loads(next(iter(response.response)))['run_id']
    response.close()
    return run_id


def wait_for(condition, seconds=8):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, 'timed out'
        time.sleep(0.02)


def test_pause_resume_and_stop(client, web, use):
    slow(web)
    use(FakeSearch(publishers(web, 200)))
    run_id = begin(client, mode='advanced')
    job = server.jobs.get(run_id)
    wait_for(lambda: job.run.count() >= 3)
    assert client.post(f'/runs/{run_id}/control', json={'action': 'pause'}).json['state'] == 'pause'
    wait_for(lambda: job.latest['stage'] == 'paused')
    held, elapsed = job.run.pages, job.run.elapsed
    time.sleep(0.4)
    assert job.run.pages == held and job.run.elapsed == elapsed and job.active
    client.post(f'/runs/{run_id}/control', json={'action': 'resume'})
    wait_for(lambda: job.run.pages > held)
    client.post(f'/runs/{run_id}/control', json={'action': 'stop'})
    done = job.result()
    assert done['stop_reason'] == 'stopped' and done['can_continue'] and done['verified'] >= 3
    assert client.post(f'/runs/{run_id}/control', json={'action': 'pause'}).status_code == 409
    assert client.post(f'/runs/{run_id}/control', json={'action': 'delete'}).status_code == 400


def test_research_survives_a_restart_and_find_more_adds_only_new_sites(client, web, use):
    use(FakeSearch(publishers(web, 60)))
    first = research(client)
    server.jobs.jobs.clear()
    again = json.loads(client.get(f"/runs/{first['run_id']}/stream").data.decode().splitlines()[-1])
    assert {row['Website'] for row in again['rows']} == {row['Website'] for row in first['rows']}
    more = research(client, continue_run=first['run_id'])
    sites = [row['Website'] for row in more['rows']]
    assert more['verified'] >= 50 and len(set(sites)) == len(sites) and {row['Website'] for row in first['rows']} <= set(sites)
    assert client.get('/runs').json['runs'][0]['id'] == first['run_id']
    assert client.get('/runs/unknown-run-id-000/stream').status_code == 410


def test_an_internal_error_keeps_results(client, web, use, monkeypatch):
    use(FakeSearch(publishers(web, 3)))
    monkeypatch.setattr(server.DiscoveryRun, 'take_roundup', lambda *args: 1 / 0)
    monkeypatch.setattr(server.DiscoveryRun, 'adapt', lambda self: 1 / 0)
    last = research(client)
    assert last['stage'] == 'failed' and 'internal error' in last['error']
    assert client.get(f"/runs/{last['run_id']}/stream").status_code == 200


def test_search_without_a_website(client, web, use):
    use(FakeSearch(publishers(web, 2)))
    assert research(client, keywords='handmade soap', industry='Retail')['brief']['keywords'] == ['handmade soap']
    assert client.post('/search', json={'regions': ['India'], 'mode': 'quick'}).status_code == 400
    assert client.post('/search', json=BASIC | {'regions': ['Atlantis']}).status_code == 400
    assert client.post('/search', json=BASIC | {'regions': ['Hyderabad, <b>, India']}).status_code == 400
    assert client.post('/search', json=BASIC | {'research_category': 'competitors'}).status_code == 400
    assert client.post('/search', json=BASIC | {'mode': 'custom', 'custom': {'requests': 99999}}).status_code == 400


def test_several_industries_and_locations(client, web, use):
    search = FakeSearch()
    use(search)
    done = research(client, industries=['Retail', 'Technology'], regions=['Hyderabad, Telangana, India', 'India', 'Qatar'])
    assert done['brief']['industries'] == ['Retail', 'Technology'] and done['brief']['regions'] == ['Hyderabad, Telangana, India', 'Qatar']
    assert {region for _, region, _ in search.requests} == {'Hyderabad, Telangana, India', 'Qatar'}


def test_competitor_listings_need_a_page_that_names_them(client, web, use):
    web.pages['https://directory.com/company/acme-valves'] = '<title>Acme Valves - Global business directory</title><h1>Acme Valves</h1><p>Phone 123</p>'
    web.pages['https://directory.com/'] = listing_page().replace('</html>', '<a href="/add-business">Add your business</a></html>')
    web.pages['https://directory.com/add-business'] = listing_page()
    web.pages['https://other.com/company/acme'] = '<title>Somebody else - business directory</title>'
    web.pages['https://news.com/story'] = '<title>Trade news</title><p>Acme Valves opened a plant. <a href="https://acme.com">Site</a></p>'
    use(FakeSearch(['https://directory.com/company/acme-valves', 'https://other.com/company/acme', 'https://news.com/story']))
    done = research(client, research_category='competitors', competitors='Acme Valves, https://acme.com')
    assert done['presence'] == {'directory.com': {'Acme Valves': 'https://directory.com/company/acme-valves'}}
    row = next(row for row in done['rows'] if row['Website'] == 'directory.com')
    assert row['Competitor presence'] == ['Acme Valves'] and row['Client listing status'] == 'Not checked'
    mentions = {item['Website']: item for item in done['mentions']}
    assert mentions['news.com']['Type'] == 'Mention' and mentions['news.com']['Links to competitor'] == 'Yes' and 'other.com' not in mentions


# Exports
def test_verified_listings_export_without_seo_scores(client, web, use):
    web.pages['https://pricey.com/add-business'] = listing_page('Business listing fee $49 per year.')
    web.pages['https://blocked.com/add-business'] = 403
    use(FakeSearch([*publishers(web, 3), 'https://pricey.com/add-business', 'https://blocked.com/add-business']))
    done = research(client)
    assert done['verified'] == 4 and all(row['DA'] is None for row in done['rows'])

    def report(status=200, **body):
        response = client.post(f"/runs/{done['run_id']}/report", json=body)
        assert response.status_code == status, response.json
        return response
    assert report(view='live').headers['X-Exported-Count'] == '4'
    assert report(view='free').headers['X-Exported-Count'] == '3' and report(view='paid').headers['X-Exported-Count'] == '1'
    assert report(view='awaiting').headers['X-Exported-Count'] == '4' and report(view='review').headers['X-Exported-Count'] == '1'
    report(400, view='seo')
    report(400, view='nonsense')
    chosen = list(csv.DictReader(io.StringIO(report(view='selected', format='csv', selected=['pricey.com'], notes={'pricey.com': '=1+1'}).data.decode('utf-8-sig'))))
    assert (chosen[0]['Pricing'], chosen[0]['Listing cost'], chosen[0]['Billing'], chosen[0]['Notes']) == ('Paid', '49.0', 'Yearly', "'=1+1")
    assert report(view='live', hidden=['pricey.com']).headers['X-Exported-Count'] == '3'
    book = openpyxl.load_workbook(io.BytesIO(report(view='complete').data))
    assert book.sheetnames == ['All Listings', 'Research Summary', 'Live Verified Listings', 'Free Listings', 'Paid Listings', 'Industry-Specific Listings', 'Previously Verified Listings',
                               'SEO-Qualified Listings', 'Listings Awaiting SEO Metrics', 'Competitor Opportunities', 'Needs Manual Review', 'Rejected Candidates', 'Research Statistics']
    live = book['Live Verified Listings']
    assert live.max_row == 5 and live.freeze_panes == 'A2' and live.auto_filter.ref and live['C2'].hyperlink.target.startswith('https://')
    assert client.post('/export', json={'rows': done['rows']}).status_code == 400  # the strict SEO export still needs scores


def test_publisher_text_cannot_become_a_formula():
    row = {'Directory name': '=HYPERLINK("http://x")', 'Website': 'a.com', 'Submission URL': 'https://a.com/', 'Verification': 'Live verified', 'Contact': '+1\x07', 'Evidence': ['@x']}
    details = {'rows': [row], 'pending_rows': [], 'rejected_rows': [], 'queries': [{'query': '=1+1'}], 'statistics': dict.fromkeys(
        ('Live verified', 'Research time (seconds)', 'Search requests', 'Estimated search cost (US$)'), 0), 'message': '=x', 'research_category': 'x', 'target': 1,
        'brief': {'pricing': 'any', 'submission_type': 'x'}}
    book = openpyxl.load_workbook(complete_report(details))
    cells = [cell for sheet in book for line in sheet.iter_rows() for cell in line]
    assert not any(cell.data_type == 'f' for cell in cells)
    assert any(cell.value == '=HYPERLINK("http://x")' and cell.data_type == 's' for cell in cells)


# Options and status
def test_options_and_status_work_without_any_key(client):
    options = client.get('/research-options').json
    assert options['modes']['exhaustive']['requests'] == 400 and len(options['categories']) == 14 and options['provider'] == ''
    status = client.get('/api-status').json
    assert status['configured'] is False and status['moz'] is False and status['database_ok']
    assert 'LISTINGFINDER_SERPER_API_KEY' in client.post('/api-test').json['message']


def test_public_site_limits_spending_and_hides_other_runs(client, monkeypatch):
    monkeypatch.setattr(server, 'PUBLIC', True)
    assert server.requested_limits({'mode': 'exhaustive'}).requests == 100
    assert client.get('/runs').json == {'runs': []} and client.post('/api-test').status_code == 403
    assert 'errors' not in client.get('/api-status').json


def test_website_analysis_suggests_details(client, web, use):
    use()
    web.pages['https://acme-valves.com/'] = (
        '<title>Acme Valves | Industrial valve manufacturer</title><meta name="description" content="Industrial valve manufacturer and supplier in the United States">'
        '<script type="application/ld+json">{"@type":"Organization","name":"Acme Valves Inc","address":{"addressLocality":"Houston","addressCountry":"US"}}</script>'
        '<h1>Industrial valves</h1><nav><a href="/products">Products</a><a href="/contact">Contact</a></nav>')
    web.pages['https://acme-valves.com/products'] = '<h2>Ball valves</h2><h2>Gate valves</h2><p>Manufacturing for industrial supplier teams.</p>'
    web.pages['https://acme-valves.com/contact'] = '<p>Houston, United States</p>'
    found = client.post('/analyze', json={'url': 'acme-valves.com'}).json
    assert found['business_name'] == 'Acme Valves Inc' and found['industries'][0] == 'Manufacturing' and found['sub_industry'] == 'industrial valve'
    assert {'Ball valves', 'Gate valves'} <= set(found['products']) and found['regions'] == ['USA'] and found['audience'] == 'B2B'
    assert len(found['sources']) == 3
    assert client.post('/analyze', json={'url': 'https://nowhere.com'}).status_code == 422

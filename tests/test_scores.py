"""DA, PA and Spam Score: Moz lookups, CSV imports and exports. Every score and token here is made up."""
import csv
import io
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import openpyxl
import pytest
import requests

from listingfinder import authority
from listingfinder import server
from listingfinder.engine import LIVE, PREVIOUS
from fake_web import FakeSearch, publishers

TOKEN = 'made-up-moz-token-123'
BASIC = {'industry': 'General Business', 'regions': ['Global'], 'mode': 'quick'}


def ago(days):
    return (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()


def listing(site, page='add-business', status=LIVE):
    return {'Submission URL': f'https://{site}/{page}', 'Website': site, 'Verification': status}


class Moz:
    def __init__(self):
        self.batches, self.unknown, self.reply = [], set(), None

    def post(self, url, headers=None, json=None, timeout=None):
        assert url == 'https://api.moz.com/jsonrpc' and headers['x-moz-token'] == TOKEN
        queries = [item['query'] for item in json['params']['data']['site_queries']]
        self.batches.append(queries)
        if isinstance(self.reply, Exception):
            raise self.reply
        code, body = self.reply or (200, {'result': {'results_by_site': [
            {'site_query': {'original_site_query': {'query': query}}, 'site_metrics': {'domain_authority': 44, 'page_authority': 33, 'spam_score': 2}}
            for query in queries if authority.host_key(query) not in self.unknown]}})
        return SimpleNamespace(status_code=code, json=lambda: body)


@pytest.fixture
def moz(monkeypatch):
    moz = Moz()
    monkeypatch.setattr(requests, 'post', moz.post)
    monkeypatch.setattr(authority, 'moz_settings', lambda: (TOKEN, '100'))
    monkeypatch.setattr(authority, 'observations', lambda: [])
    monkeypatch.setattr(authority, 'PAUSE_SECONDS', 0)
    return moz


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, 'reviewed_rows', lambda *args, **kwargs: [])
    return server.app.test_client()


def used():
    with authority.connect() as db:
        return db.execute('SELECT COALESCE(SUM(rows), 0) FROM moz_usage').fetchone()[0]


def research(client, web, use, count=3):
    use(FakeSearch(publishers(web, count)))
    response = client.post('/search?stream=1', json=BASIC)
    return json.loads(response.data.splitlines()[-1])


def exported(client, run_id, **body):
    response = client.post(f'/runs/{run_id}/report', json={'view': 'live', 'format': 'csv'} | body)
    assert response.status_code == 200, response.json
    return {authority.host_key(row['Submission URL']): row for row in csv.DictReader(io.StringIO(response.data.decode('utf-8-sig')))}


# Moz lookups
def test_moz_rows_go_only_to_listings_without_recent_scores(moz):
    authority.import_csv(f'domain,da,pa,spam score\nrecent.com,50,40,1\n', ago(29))
    authority.import_csv(f'domain,da,pa,spam score\nold.com,50,40,1\n', ago(31))
    authority.import_csv(f'domain,pa\nno-da.com,40\n', ago(2))
    rows, message = authority.fill([listing(site) for site in ('recent.com', 'old.com', 'no-da.com', 'blank.com')], live=True)
    assert moz.batches == [['https://old.com/', 'https://no-da.com/', 'https://blank.com/']]
    assert [row['DA'] for row in rows] == [50, 44, 44, 44] and rows[0]['Metric provider'] == 'CSV import'
    assert message == 'Moz returned scores for 3 of 3 websites. 97 of 100 Moz rows are left this month.' and used() == 3
    assert authority.fill(rows, live=True)[1] == 'Every listing already has scores from the last 30 days.' and len(moz.batches) == 1


def test_each_homepage_is_sent_once_and_stored_as_a_homepage(moz):
    rows, _ = authority.fill([listing('a.com', 'add'), listing('a.com', 'submit?type=1'), listing('www.a.com', 'other')], live=True)
    assert moz.batches == [['https://a.com/']] and used() == 1
    assert all((row['DA'], row['PA'], row['Spam score'], row['PA scope'], row['PA URL']) == (44, 33, 2, 'Homepage', 'https://a.com/') for row in rows)
    with authority.connect() as db:
        assert db.execute('SELECT url, scope FROM authority').fetchall() == [('https://a.com/', 'Homepage')]


def test_live_verified_listings_come_first(moz, monkeypatch):
    monkeypatch.setattr(authority, 'moz_settings', lambda: (TOKEN, '2'))
    rows = [listing('previous.com', status=PREVIOUS), listing('live1.com'), listing('live2.com')]
    _, message = authority.fill(rows, live=True)
    assert moz.batches == [['https://live1.com/', 'https://live2.com/']]
    assert '0 of 2 Moz rows are left this month. 1 more website needs scores.' in message and 'Select' not in message
    _, message = authority.fill(rows, live=True)
    assert 'monthly Moz limit is reached: 2 of 2 rows used' in message and len(moz.batches) == 1


def test_a_lookup_takes_at_most_fifty_sites_and_says_what_is_left(moz):
    rows = [listing(f'site{number}.com') for number in range(70)]
    assert '20 more websites need scores. Select Get Moz scores again.' in authority.fill(rows, live=True)[1]
    authority.fill(rows, live=True)
    assert [len(batch) for batch in moz.batches] == [50, 20] and all(row['DA'] == 44 for row in rows)


def test_a_site_moz_does_not_know_is_not_paid_for_twice(moz):
    moz.unknown = {'unknown.com'}
    rows = [listing('unknown.com'), listing('known.com')]
    assert 'scores for 1 of 2' in authority.fill(rows, live=True)[1]
    assert 'Moz has no scores' in authority.fill(rows, live=True)[1] and used() == 2


def test_an_old_page_score_gives_way_to_a_newer_homepage_score(moz):
    page = authority.record('https://a.com/add-business', 'Listing URL', (10, 5, 1), 'Moz API', ago(40))
    with authority.connect() as db:
        authority._store(db, [page])
    rows, _ = authority.fill([listing('a.com')], live=True)
    assert rows[0]['DA'] == 44
    authority.fill(rows, live=True)
    assert used() == 1


@pytest.mark.parametrize('reply, words, counted', [
    ((401, {}), 'rejected the token', 0), ((403, {}), 'rejected the token', 0), ((429, {}), 'no rows left', 0), ((503, {}), 'HTTP 503', 1),
    ((200, {'error': {'status': 401, 'message': TOKEN}}), 'rejected the token', 0), ((200, {'error': {'code': -1}}), 'refused the lookup', 0),
    ((200, ['odd']), 'refused the lookup', 0), (requests.Timeout(TOKEN), 'did not answer in time', 1), (requests.ConnectionError(TOKEN), 'could not be reached', 1)])
def test_moz_errors_are_clear_and_a_refusal_costs_nothing(moz, client, monkeypatch, reply, words, counted):
    monkeypatch.setattr(server, 'moz_settings', authority.moz_settings)
    moz.reply = reply
    answer = client.post('/authority', json={'rows': [listing('a.com')]})
    assert answer.status_code == 200 and words in answer.json['message'] and TOKEN not in answer.text
    assert used() == counted and answer.json['moz'] is True


def test_the_message_without_a_token(client, moz, monkeypatch):
    monkeypatch.setattr(authority, 'moz_settings', lambda: ('', '50'))
    authority.import_csv('domain,da,spam\na.com,50,1\n', ago(1))
    answer = client.post('/authority', json={'rows': [listing('a.com'), listing('b.com')]}).json
    assert answer['message'] == 'DA and Spam Score need a Moz token or a CSV import. 1 of 2 listings have scores.' and answer['moz'] is False
    assert not moz.batches
    script = client.get('/research.js').text
    assert "DA and Spam Score need a Moz token or a CSV import. " in script and "' listings have scores.'" in script


def test_a_second_lookup_has_to_wait(moz, monkeypatch):
    monkeypatch.setattr(authority, 'PAUSE_SECONDS', 10)
    authority.fill([listing('a.com')], live=True)
    assert 'Wait 10 seconds' in authority.fill([listing('b.com')], live=True)[1] and len(moz.batches) == 1


# Imports
@pytest.mark.parametrize('text', [
    'URL,DA,PA,Spam Score\nhttps://a.com/add-business,45,30,3%\n', '\ufeffDomain;Domain Authority;Page Authority;Spam Score (%)\r\na.com;45;30;3\r\n',
    'Website\tMoz DA\tMoz PA\tSpam_Score\nwww.a.com\t45\t30\t3\n', 'Url,DA,Home Page PA,SS\na.com/some/page,45,30,3\n',
    'url,da,pa,spam\nhttp://www.a.com/add-business/,45,30,3\n'])
def test_checker_exports_are_understood(text):
    authority.import_csv(text, ago(1))
    row = authority.attach([listing('a.com')])[0]
    assert (row['DA'], row['PA'], row['Spam score'], row['Metric date']) == (45, 30, 3, ago(1))


@pytest.mark.parametrize('body, words', [
    ({'csv': 'name,colour\na.com,red\n', 'checked_on': ago(1)}, 'No scores were found'), ({'csv': 'url,da\na.com,40\n'}, 'Enter the date'),
    ({'csv': 'url,da\na.com,40\n', 'checked_on': ago(-5)}, 'cannot be in the future'), ({'checked_on': ago(1)}, 'Choose a CSV'), ({'csv': 'url,da\n', 'rows': 'x'}, 'Send the listings')])
def test_an_unusable_import_is_explained_and_saves_nothing(client, body, words):
    answer = client.post('/import', json={'rows': [listing('a.com')]} | body)
    assert answer.status_code == 400 and words in answer.json['error']
    with authority.connect() as db:
        assert not db.execute('SELECT * FROM authority').fetchall()


def test_imported_and_fetched_scores_reach_the_reports_and_a_reopened_run(client, web, use, moz, monkeypatch):
    done = research(client, web, use)
    assert all(row.get('DA') is None for row in done['rows']) and not exported(client, done['run_id'])['directory000.com']['DA']
    answer = client.post('/import', json={'rows': done['rows'], 'checked_on': ago(1), 'csv': 'url,da,pa,spam score\ndirectory000.com,61,30,1\nelsewhere.com,5,5,5\n'}).json
    assert answer['message'] == 'Imported scores for 2 URLs. 1 of your listings uses them.' and answer['scores'] == []
    monkeypatch.setattr(server, 'moz_settings', authority.moz_settings)
    fetched = client.post('/authority', json={'rows': answer['rows']}).json['rows']
    assert sorted(row['DA'] for row in fetched) == [44, 44, 61] and [sorted(batch) for batch in moz.batches] == [['https://directory001.com/', 'https://directory002.com/']]
    report = exported(client, done['run_id'])
    assert [report[f'directory00{number}.com']['DA'] for number in range(3)] == ['61.0', '44.0', '44.0']
    assert report['directory000.com']['SEO metric source'] == 'CSV import' and report['directory001.com']['SEO metric source'] == 'Moz API'
    assert len(exported(client, done['run_id'], view='seo')) == 3
    book = openpyxl.load_workbook(io.BytesIO(client.post(f"/runs/{done['run_id']}/report", json={}).data))
    assert book['SEO-Qualified Listings'].max_row == 4 and book['Listings Awaiting SEO Metrics']['A2'].value == 'No rows in this section.'
    server.jobs.jobs.clear()
    reopened = json.loads(client.get(f"/runs/{done['run_id']}/stream").data.splitlines()[-1])
    assert sorted(row['DA'] for row in reopened['rows']) == [44, 44, 61]


# Public site
def test_a_public_site_keeps_imports_in_the_browser_and_still_exports_them(client, web, use, moz, monkeypatch):
    monkeypatch.setattr(server, 'PUBLIC', True)
    monkeypatch.setattr(server, 'moz_settings', authority.moz_settings)
    done = research(client, web, use)
    answer = client.post('/import', json={'rows': done['rows'], 'checked_on': ago(1), 'csv': 'url,da,pa,spam score\ndirectory000.com,61,30,1\n'}).json
    assert next(row for row in answer['rows'] if row['Website'] == 'directory000.com')['DA'] == 61
    with authority.connect() as db:
        assert not db.execute('SELECT * FROM authority').fetchall()
    assert not exported(client, done['run_id'])['directory000.com']['DA']  # another visitor's export
    mine = exported(client, done['run_id'], scores=answer['scores'])
    assert mine['directory000.com']['DA'] == '61.0' and not mine['directory001.com']['DA']
    assert len(exported(client, done['run_id'], scores=answer['scores'], view='seo')) == 1
    again = client.post('/apply-scores', json={'rows': done['rows'], 'scores': answer['scores']}).json['rows']
    assert next(row for row in again if row['Website'] == 'directory000.com')['DA'] == 61
    assert not moz.batches


def test_a_public_site_never_spends_moz_rows(client, web, use, moz, monkeypatch):
    monkeypatch.setattr(server, 'PUBLIC', True)
    monkeypatch.setattr(server, 'moz_settings', authority.moz_settings)
    done = research(client, web, use)
    refused = client.post('/authority', json={'rows': done['rows']})
    assert refused.status_code == 403 and 'Import a CSV' in refused.json['error']
    assert not moz.batches and used() == 0 and client.get('/research-options').json['moz'] is False


def test_scores_from_a_browser_are_checked():
    good = {'url': 'https://a.com/', 'scope': 'Homepage', 'da': 40, 'pa': 30, 'spam': 1, 'provider': 'Tool', 'checked': ago(1), 'source': 'javascript:alert(1)'}
    bad = [None, 'x', {}, dict(good, scope='Other'), dict(good, url=5), dict(good, da=500, pa=None, spam='x')]
    assert authority.browser_scores([good, *bad]) == [('https://a.com/', 'Homepage', 'a.com', 40, 30, 1, 'Tool', ago(1), '')]
    assert authority.browser_scores('nonsense') == [] and authority.browser_scores([dict(good, checked=ago(-9))])[0][7] == ''


def test_the_results_tools_offer_both_controls_without_inline_code(client):
    page, script = client.get('/').text, client.get('/research.js').text
    for control in ('id="get-moz"', 'id="import-form"', 'type="date" id="import-date" required', 'Import scores (CSV)', 'Get Moz scores'):
        assert control in page
    assert "$('get-moz').addEventListener" in script and "$('get-moz').hidden=!options||options.public" in script

"""The Serper adapter, its credits and saved pages. Every reply here is made up."""
from types import SimpleNamespace

import pytest
import requests

from listingfinder import search_provider
from listingfinder import server
from listingfinder import usage
from listingfinder.brief import Brief
from listingfinder.discovery import DiscoveryRun
from fake_web import FakeSearch, publishers
from listingfinder.search_provider import OK, SearchPage, SerperSearch
from listingfinder.settings import SERPER, Limits

DUBAI = 'Dubai, United Arab Emirates'


def reply(status=200, body=None, headers=None):
    return SimpleNamespace(status_code=status, headers=headers or {}, json=lambda: body or {})


def google(count=10, credits=1, **extra):
    return reply(body={'organic': [{'title': f'Site {n}', 'link': f'https://site{n}.com/', 'snippet': 'Add your business'} for n in range(count)], 'credits': credits} | extra)


def serper(monkeypatch, *replies):
    calls, waits, queue = [], [], list(replies)

    def post(url, **options):
        calls.append(dict(options, url=url, json=dict(options['json'])))
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(search_provider.requests, 'post', post)
    monkeypatch.setattr(search_provider, 'sleep', waits.append)
    monkeypatch.setenv('LISTINGFINDER_SERPER_REQUESTS_PER_SECOND', '9000')
    monkeypatch.setattr(search_provider.serper_pace, 'next', 0)
    return SerperSearch('secret'), calls, waits


def test_request_targets_the_place(monkeypatch):
    provider, calls, _ = serper(monkeypatch, google())
    page = provider.search('business directory', DUBAI, 3)
    assert calls[0]['url'] == 'https://google.serper.dev/search' and calls[0]['headers']['X-API-KEY'] == 'secret'
    assert calls[0]['json'] == {'q': 'business directory', 'gl': 'ae', 'hl': 'en', 'num': 10, 'page': 3, 'location': DUBAI}
    assert (page.status, page.more, len(page.hits), page.billed) == (OK, True, 10, 1)


@pytest.mark.parametrize('region, query, expected', [
    ('United Kingdom', 'directory', ('gb', 'en')), ('India', '\u092d\u093e\u0930\u0924', ('in', 'hi')), ('Qatar', 'directory', ('qa', 'en')),
    ('Singapore', 'directory', ('sg', 'en')), ('Global', 'directory', ('', 'en')), (DUBAI, '\u062f\u0644\u064a\u0644', ('ae', 'ar'))])
def test_country_and_language(region, query, expected):
    assert SerperSearch('x').locale(region, query) == expected


def test_a_us_city_uses_the_full_country_name(monkeypatch):
    provider, calls, _ = serper(monkeypatch, google())
    provider.search('directory', 'Houston, Texas, USA')
    assert calls[0]['json']['location'] == 'Houston, Texas, United States'


@pytest.mark.parametrize('answer, status', [
    (reply(403, {'message': 'Unauthorized.', 'statusCode': 403}), 'key rejected'), (reply(400, {'message': 'Not enough credits'}), 'quota reached'),
    (reply(402), 'quota reached'), (reply(200, {}), 'empty'), (reply(400, {'message': 'Bad request'}), 'error')])
def test_failures_that_should_not_be_repeated(monkeypatch, answer, status):
    provider, calls, _ = serper(monkeypatch, answer)
    assert provider.search('x', 'India').status == status and len(calls) == 1


@pytest.mark.parametrize('failure', [reply(500), reply(429), requests.Timeout(), requests.ConnectionError()])
def test_temporary_failures_are_retried(monkeypatch, failure):
    provider, calls, _ = serper(monkeypatch, failure, google())
    page = provider.search('x', 'India')
    assert (page.status, page.calls, page.billed, len(calls)) == (OK, 2, 1, 2)
    assert usage.summary(SERPER)['total_billed'] == 1


def test_a_refused_pattern_or_place_is_simplified_once(monkeypatch):
    refused = reply(400, {'message': 'Query pattern not allowed for free accounts'})
    provider, calls, _ = serper(monkeypatch, refused, google(), google())
    assert provider.search('site:.in "add your business" -site:a.com directory', 'India').status == OK
    assert calls[1]['json']['q'] == 'add your business directory'
    provider.search('intitle:"write for us" marketing', 'India')
    assert calls[2]['json']['q'] == 'marketing' and len(calls) == 3
    provider, calls, _ = serper(monkeypatch, reply(400, {'message': 'Invalid location'}), google(), google())
    assert provider.search('directory', 'Smalltown, India').status == OK and 'location' not in calls[1]['json']
    provider.search('directory two', 'Smalltown, India')
    assert 'location' not in calls[2]['json']


def test_credits_come_from_the_reply_and_stop_at_the_limit(monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_SERPER_CREDITS', '4')
    provider, calls, _ = serper(monkeypatch, google(credits=2), google(credits=1), reply(500), google(credits=1), google())
    assert [provider.search(text, 'India').billed for text in 'abc'] == [2, 1, 1]
    assert provider.search('d', 'India').status == 'quota reached' and len(calls) == 4
    summary = usage.summary(SERPER)
    assert (summary['total_billed'], summary['left'], summary['total_cost'], summary['renews']) == (4, 0, 0, False)
    usage._month.clear()  # as after a restart
    assert provider.search('e', 'India').status == 'quota reached'


def test_larger_pages_reserve_two_credits(monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_SERPER_RESULTS', '50')
    provider, calls, _ = serper(monkeypatch, google(50, credits=2))
    run = DiscoveryRun(Brief(['India']), limits=Limits(50, 3, 10, 10), listing_key=server.listing_key, providers=[provider])
    page = provider.search('x', 'India', permit=lambda: run.permit(provider))
    assert (page.calls, page.billed, run.calls, calls[0]['json']['num']) == (2, 2, 2, 50)
    assert run.out_of_budget() == 'searches'


def test_saved_pages_survive_a_restart_and_can_be_turned_off(monkeypatch):
    provider, calls, _ = serper(monkeypatch, google(), google(3))
    provider.search('Business directory', 'India')
    search_provider.cache.clear()
    page = SerperSearch('secret').search('business  directory', 'India')
    assert (page.status, len(page.hits), page.calls, page.billed, len(calls)) == (OK, 10, 0, 0, 1)
    search_provider.cache.clear()
    monkeypatch.setenv('LISTINGFINDER_SERPER_CACHE_HOURS', '0')
    assert len(provider.search('business directory', 'India').hits) == 3


def test_submission_sitelinks_and_related_searches_are_read(monkeypatch):
    body = {'organic': [{'title': 'A', 'link': 'https://a.com/', 'sitelinks': [{'title': 'Add your business', 'link': 'https://a.com/add'}, {'title': 'News', 'link': 'https://a.com/news'}]}],
            'relatedSearches': [{'query': 'free business listing sites in india'}, {}], 'credits': 1}
    provider, _, _ = serper(monkeypatch, reply(body=body))
    page = provider.search('x', 'India')
    assert [hit['href'] for hit in page.hits] == ['https://a.com/', 'https://a.com/add'] and page.related == ['free business listing sites in india']


def test_useful_related_searches_join_the_plan(monkeypatch):
    run = DiscoveryRun(Brief(['India']), limits=Limits(50, 100, 100, 100), listing_key=server.listing_key, providers=[])
    query = run.queries.pop(0)
    hits = [{'href': f'https://dir{n}.com/add', 'title': 'Business directory', 'body': 'Add your business'} for n in range(5)]
    search = FakeSearch()
    run.take_search(query, search, SearchPage(hits, OK, related=['rajasthan yellow pages submit site', 'how to list a business', 'cricket score']))
    assert [item.text for item in run.queries if item.family == 'related'] == ['rajasthan yellow pages submit site']


def test_searching_stops_when_the_queue_should_reach_the_target(web):
    run = DiscoveryRun(Brief(['Global']), limits=Limits(50, 100, 500, 100), listing_key=server.listing_key, providers=[])
    run.source_checked['type'], run.verified = 60, {str(n): {} for n in range(40)}
    run.queue = [None] * 10
    assert not run.enough_queued()
    run.queue = [None] * 25
    assert run.enough_queued()


def test_the_run_moves_on_when_credits_run_out(monkeypatch, web, use):
    provider, calls, _ = serper(monkeypatch, reply(400, {'message': 'Not enough credits'}))
    provider.parallel = 1
    backup = FakeSearch(publishers(web, 60))
    use(provider, backup)
    from listingfinder.discovery import DiscoveryRun as Run
    from listingfinder import jobs
    run = Run(Brief(['Global']), limits=Limits(50, 100, 500, 60), listing_key=server.listing_key, providers=[provider, backup])
    for _ in run.execute(jobs.search_pool, jobs.page_pool):
        pass
    assert run.stop_reason == 'target' and len(calls) == 1 and 'Continued with' in run.notices()


def test_the_key_stays_private(monkeypatch, caplog):
    monkeypatch.setenv('LISTINGFINDER_SERPER_API_KEY', 'top-secret-key')
    serper(monkeypatch, google(), reply(403, {'message': 'Unauthorized.'}))
    monkeypatch.setattr(search_provider.requests, 'get', lambda *a, **k: reply(body={'balance': 2499}))
    client = server.app.test_client()
    bodies = [client.post('/api-test').data, client.post('/api-test').data, client.get('/api-status').data, client.get('/research-options').data, client.get('/').data]
    assert b'2,499 credits left' in bodies[0] and b'credits left' not in bodies[1]
    assert not any(b'top-secret' in body for body in bodies) and 'top-secret' not in caplog.text
    assert client.get('/research-options').json['provider'] == SERPER

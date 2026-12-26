from types import SimpleNamespace

import pytest
import requests

from listingfinder import search_provider
from listingfinder import server
from listingfinder import settings
from listingfinder import usage
from listingfinder.search_provider import BraveSearch, FreeWebSearch, configured_providers

DUBAI = 'Dubai, United Arab Emirates'


def reply(status=200, body=None, headers=None):
    return SimpleNamespace(status_code=status, headers=headers or {}, json=lambda: body or {})


def brave(monkeypatch, *replies):
    calls, waits, queue = [], [], list(replies)

    def get(url, **options):
        calls.append(options)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(search_provider.requests, 'get', get)
    monkeypatch.setattr(search_provider, 'sleep', waits.append)
    monkeypatch.setenv('LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND', '9000')
    monkeypatch.setattr(search_provider.pace, 'next', 0)
    return BraveSearch('secret'), calls, waits


def results(more=True):
    return reply(body={'query': {'more_results_available': more}, 'web': {'results': [{'url': 'https://a.com', 'title': 'A', 'description': 'B'}, {'title': 'no url'}]}})


def test_brave_request_and_page(monkeypatch):
    provider, calls, _ = brave(monkeypatch, results())
    page = provider.search('business directory', 'India', 3)
    assert calls[0]['params'] | {'offset': 2, 'count': 20, 'country': 'IN', 'search_lang': 'en'} == calls[0]['params']
    assert calls[0]['headers']['X-Subscription-Token'] == 'secret'
    assert (page.status, page.more, len(page.hits)) == ('ok', True, 1)


@pytest.mark.parametrize('region, query, expected', [
    (DUBAI, 'directory', ('ALL', 'en')), (DUBAI, 'دليل الشركات', ('ALL', 'ar')),
    ('United Kingdom', 'directory', ('GB', 'en')), ('India', 'भारत', ('IN', 'hi')),
    ('Brazil', 'cadastrar empresa grátis', ('BR', 'pt-br')), ('Global', 'directory', ('ALL', 'en'))])
def test_brave_locale(region, query, expected):
    assert BraveSearch('x').locale(region, query) == expected


@pytest.mark.parametrize('answer, status', [
    (reply(429, {'error': {'code': 'QUOTA_LIMITED'}}), 'quota reached'), (reply(402), 'quota reached'),
    (reply(422, {'error': {'code': 'SUBSCRIPTION_TOKEN_INVALID'}}), 'key rejected'), (reply(401), 'key rejected'),
    (reply(200, {}), 'empty'), (reply(422, {'error': {'code': 'OPTION_NOT_IN_PLAN'}}), 'error')])
def test_brave_failures(monkeypatch, answer, status):
    provider, calls, _ = brave(monkeypatch, answer)
    assert provider.search('x', 'India').status == status and len(calls) == 1


def test_brave_honours_the_requested_wait(monkeypatch):
    limited = reply(429, {'error': {'code': 'RATE_LIMITED'}}, {'X-RateLimit-Reset': '2, 1419704'})
    provider, _, waits = brave(monkeypatch, limited, results())
    page = provider.search('x', 'India')
    assert (page.status, page.calls, page.billed) == ('ok', 2, 1) and 2 <= waits[0] < 2.3
    search_provider.cache.clear()
    provider, calls, waits = brave(monkeypatch, reply(429, {}, {'Retry-After': '90'}))
    assert provider.search('x', 'India').status == 'rate limited' and not waits and len(calls) == 1


def test_free_search_retries_and_drops_unusable_links(monkeypatch):
    answers = [[{'href': '/go/v1/x', 'title': '', 'body': ''}], [{'href': 'https://a.com', 'title': '', 'body': ''}]]
    monkeypatch.setattr(search_provider, 'DDGS', lambda **options: SimpleNamespace(text=lambda *a, **k: answers.pop(0)))
    page = FreeWebSearch().search('x', 'India')
    assert (page.status, page.calls, len(page.hits)) == ('ok', 2, 1)


def test_providers_work_independently(monkeypatch):
    assert [item.name for item in configured_providers()] == ['Free web search']
    monkeypatch.setenv('LISTINGFINDER_BRAVE_API_KEY', 'k')
    assert [item.name for item in configured_providers()] == ['Brave Search API', 'Free web search']
    monkeypatch.setenv('LISTINGFINDER_SERPER_API_KEY', 's')
    assert [item.name for item in configured_providers()] == ['Serper Google Search', 'Brave Search API', 'Free web search']


def test_env_file_and_limits(monkeypatch, tmp_path):
    env = tmp_path / '.env'
    env.write_text('LISTINGFINDER_SEARCH_BUDGET="7"\nDATABASE_URL=postgres://x\nLISTINGFINDER_PAGE_BUDGET=\n')
    monkeypatch.setenv('LISTINGFINDER_SEARCH_BUDGET', '')
    monkeypatch.delenv('LISTINGFINDER_SEARCH_BUDGET')
    monkeypatch.delenv('DATABASE_URL', raising=False)
    settings.load_env_file(env)
    import os
    assert 'DATABASE_URL' not in os.environ
    assert settings.research_limits('deep').requests == 7 and settings.research_limits('deep').pages == 900
    monkeypatch.setenv('LISTINGFINDER_MAX_SECONDS', '-4')
    assert settings.research_limits('advanced').seconds == 1500


@pytest.mark.parametrize('failure, status', [(reply(500), 'error'), (requests.Timeout(), 'timeout'), (requests.ConnectionError(), 'error')])
def test_temporary_failures_back_off_and_recover(monkeypatch, failure, status):
    provider, calls, waits = brave(monkeypatch, failure, failure, results())
    page = provider.search('x', 'India')
    assert (page.status, page.calls, page.billed) == ('ok', 3, 1)
    waits = [wait for wait in waits if wait > 0.1]  # leave out the short gaps between requests
    assert waits[1] > waits[0]
    search_provider.cache.clear()
    provider, calls, _ = brave(monkeypatch, *[failure] * 4)
    assert provider.search('x', 'India').status == status and len(calls) == 4


def test_retries_stay_inside_the_budget(monkeypatch):
    provider, calls, _ = brave(monkeypatch, *[reply(500)] * 4)
    left = [True, True, False]
    page = provider.search('x', 'India', permit=lambda: left.pop(0))
    assert (page.status, page.calls, len(calls)) == ('error', 2, 2)
    assert provider.search('y', 'India', permit=lambda: False).status == 'budget reached'


def test_repeated_search_is_served_from_memory_for_free(monkeypatch):
    provider, calls, _ = brave(monkeypatch, results())
    provider.search('Business  directory', 'India')
    page = provider.search('business directory', 'India')
    assert (page.status, page.calls, page.billed, len(calls)) == ('ok', 0, 0, 1)


def test_monthly_limit_and_usage_are_recorded(monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_MONTHLY_REQUESTS', '2')
    provider, calls, _ = brave(monkeypatch, results(), reply(401), results())
    provider.search('a', 'India')
    provider.search('b', 'India')
    assert provider.search('c', 'India').status == 'quota reached' and len(calls) == 2
    summary = usage.summary(provider.name)
    assert (summary['month_requests'], summary['month_billed'], summary['month_cost']) == (2, 1, 0.005)
    assert summary['errors'][0]['status'] == 'key rejected' and summary['last_success']
    usage._month.clear()
    assert provider.search('d', 'India').status == 'quota reached'


def test_the_key_never_reaches_a_response_or_the_log(monkeypatch, caplog):
    monkeypatch.setenv('LISTINGFINDER_BRAVE_API_KEY', 'top-secret-key')
    brave(monkeypatch, reply(401))
    client = server.app.test_client()
    bodies = [client.get('/api-status').data, client.post('/api-test').data, client.get('/research-options').data, client.get('/').data]
    assert b'rejected' in bodies[1]
    assert not any(b'top-secret' in body for body in bodies) and 'top-secret' not in caplog.text


def test_modes_and_custom_limits():
    assert [(item.target, item.requests) for item in settings.MODES.values()] == [(25, 30), (50, 100), (100, 200), (200, 400)]
    custom = settings.research_limits('custom', {'target': 70, 'requests': 40, 'cost': 0.1})
    assert (custom.target, custom.requests, custom.cost) == (70, 40, 0.1)
    for bad in ({'target': 0}, {'requests': 5000}, {'depth': 'x'}, {'cost': -1}, {'seconds': True}):
        with pytest.raises(ValueError):
            settings.research_limits('custom', bad)

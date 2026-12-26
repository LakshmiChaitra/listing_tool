from types import SimpleNamespace

import pytest
import requests

import search_provider
import settings
from search_provider import BraveSearch, FreeWebSearch, configured_providers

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
    (reply(500), 'error'), (requests.Timeout(), 'timeout'), (requests.ConnectionError(), 'error'), (reply(200, {}), 'empty')])
def test_brave_failures(monkeypatch, answer, status):
    provider, calls, _ = brave(monkeypatch, answer)
    assert provider.search('x', 'India').status == status and len(calls) == 1


def test_brave_honours_the_requested_wait(monkeypatch):
    limited = reply(429, {'error': {'code': 'RATE_LIMITED'}}, {'X-RateLimit-Reset': '2, 1419704'})
    provider, _, waits = brave(monkeypatch, limited, results())
    page = provider.search('x', 'India')
    assert (page.status, page.calls, waits) == ('ok', 2, [2.0])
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


def test_env_file_and_limits(monkeypatch, tmp_path):
    env = tmp_path / '.env'
    env.write_text('LISTINGFINDER_SEARCH_BUDGET="7"\nDATABASE_URL=postgres://x\nLISTINGFINDER_PAGE_BUDGET=\n')
    monkeypatch.setenv('LISTINGFINDER_SEARCH_BUDGET', '')
    monkeypatch.delenv('LISTINGFINDER_SEARCH_BUDGET')
    monkeypatch.delenv('DATABASE_URL', raising=False)
    settings.load_env_file(env)
    import os
    assert 'DATABASE_URL' not in os.environ
    assert settings.run_limits(50) == (7, 400, 150)
    monkeypatch.setenv('LISTINGFINDER_MAX_SECONDS', '-4')
    assert settings.run_limits(100)[2] == 270

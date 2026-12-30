"""Visitors research with their own Serper key. Every key and provider reply here is made up."""
import gc
import json
import logging
import sqlite3
import time
from collections import deque
from threading import Thread
from types import FunctionType, MethodType, ModuleType, SimpleNamespace

import pytest
import requests

from listingfinder import ai_discovery
from listingfinder import authority
from listingfinder import credentials
from listingfinder import discovery
from listingfinder import jobs
from listingfinder import public_web
from listingfinder import search_provider
from listingfinder import server
from listingfinder import storage
from listingfinder import usage
from listingfinder.credentials import Credentials
from listingfinder.settings import BRAVE, SERPER
from fake_web import publishers

KEY, OTHER = 'test-secret-key-123456', 'other-secret-key-654321'
OWNER = {'LISTINGFINDER_SERPER_API_KEY': 'owner-serper-key-1', 'LISTINGFINDER_BRAVE_API_KEY': 'owner-brave-key-1', 'LISTINGFINDER_OPENAI_API_KEY': 'owner-openai-key-1'}
BASIC = {'industry': 'General Business', 'regions': ['India'], 'mode': 'quick'}
# Taken before the `use` fixture replaces them.
REAL = {name: getattr(discovery, name) for name in ('configured_providers', 'ai_search_enabled')}


class Net:
    """The three providers, answering by key."""
    def __init__(self, web):
        self.sent, self.fail, self.delay, self.error = [], {}, 0, None
        self.urls = publishers(web, 200)

    def answer(self, key, url, body):
        self.sent.append((key, url, body))
        if self.delay:
            time.sleep(self.delay)
        if self.error:
            raise self.error
        code, data = self.fail.get(key, (200, None))
        if data is None and 'openai' in url:
            data = {'output': [{'type': 'message', 'content': [{'annotations': [{'type': 'url_citation', 'url': self.urls[150]}]}]}]}
        elif data is None:
            start = len(self.sent) * 10 % 150
            data = {'organic': [{'title': 'Business directory', 'link': link, 'snippet': 'Add your business'} for link in self.urls[start:start + 10]], 'credits': 1}
        response = SimpleNamespace(status_code=code, headers={}, json=lambda: data)

        def check():
            if code >= 400:
                raise requests.HTTPError(f'{code} error', response=response)
        response.raise_for_status = check
        return response

    def post(self, url, headers=None, json=None, **options):
        return self.answer(headers.get('X-API-KEY') or headers['Authorization'].removeprefix('Bearer '), url, json)

    def get(self, url, headers=None, params=None, **options):
        return self.answer(headers.get('X-Subscription-Token') or headers.get('X-API-KEY') or headers['Authorization'].removeprefix('Bearer '), url, params)

    def keys(self):
        return {key for key, _, _ in self.sent}


@pytest.fixture
def net(web, use, monkeypatch):
    use()
    net = Net(web)
    for name, function in REAL.items():
        monkeypatch.setattr(discovery, name, function)
    monkeypatch.setattr(server, 'reviewed_rows', lambda *args, **kwargs: [])
    monkeypatch.setattr(requests, 'post', net.post)
    monkeypatch.setattr(requests, 'get', net.get)
    monkeypatch.setattr(search_provider, 'DDGS', lambda **options: SimpleNamespace(text=lambda *args, **kwargs: []))
    monkeypatch.setattr(search_provider, 'sleep', lambda seconds: None)
    return net


@pytest.fixture
def owner(monkeypatch):
    for name, value in OWNER.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def client():
    return server.app.test_client()


def headers(serper='', token=''):
    values = {'X-Serper-Key': serper, 'X-Run-Token': token}
    return {name: value for name, value in values.items() if value}


def research(client, key=KEY, **body):
    """Run to the end. Returns the final result and the control token."""
    public_web.recent_pages.clear()
    sent = key if isinstance(key, dict) else headers(key)
    response = client.post('/search?stream=1', json=BASIC | body, headers=sent)
    assert response.status_code == 200, response.json
    return json.loads(response.data.decode().splitlines()[-1]), response.headers.get('X-Run-Token', '')


def begin(client, sent, **body):
    response = client.post('/search?stream=1', json=BASIC | body, headers=sent, buffered=False)
    assert response.status_code == 200
    run_id = json.loads(next(iter(response.response)))['run_id']
    response.close()
    return run_id, response.headers['X-Run-Token']


def wait_for(condition, seconds=8):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, 'timed out'
        time.sleep(0.02)


def tree_text(root):
    """Every string reachable from an object, through attributes, containers, closures and bound methods."""
    found, seen, waiting = [], set(), [root]
    while waiting:
        item = waiting.pop()
        if id(item) in seen or isinstance(item, (type, ModuleType)):
            continue
        seen.add(id(item))
        if isinstance(item, (str, bytes)):
            found.append(item if isinstance(item, str) else item.decode('latin-1'))
        elif isinstance(item, dict):
            waiting += [*item.keys(), *item.values()]
        elif isinstance(item, (list, tuple, set, frozenset, deque)):
            waiting += item
        elif isinstance(item, MethodType):
            waiting += [item.__self__, item.__func__]
        elif isinstance(item, FunctionType):
            waiting += [cell.cell_contents for cell in item.__closure__ or ()]
        elif hasattr(item, '__dict__'):
            waiting.append(vars(item))
    return '\n'.join(found)


# Credentials
@pytest.mark.parametrize('bad', ['short', 'x' * 301, 'has a space inside', 'line\tbreak-in-key', 'non-ascii-key-\xe9\xe9'])
def test_malformed_keys_get_a_clear_error_that_does_not_repeat_them(client, net, bad):
    response = client.post('/search?stream=1', json=BASIC, headers={'X-Serper-Key': bad})
    assert response.status_code == 400 and 'Serper key is not valid' in response.json['error'] and bad not in response.json['error']
    assert not net.sent


def test_keys_are_trimmed_and_never_shown_by_repr():
    request = SimpleNamespace(headers={'X-Serper-Key': f'  {KEY} '})
    found = credentials.read_keys(request, hosted=False)
    assert found.serper == KEY and KEY not in repr(found) and KEY not in repr(search_provider.keyed_providers(found))


# Providers
def test_a_search_key_replaces_every_owner_key(owner):
    names = lambda given: [(item.name, getattr(item, 'key', '')) for item in search_provider.configured_providers(given)]
    assert names(Credentials(serper=KEY)) == [(SERPER, KEY), ('Free web search', '')]
    assert [key for _, key in names(None)] == ['owner-serper-key-1', 'owner-brave-key-1', '']
    assert names(Credentials()) == names(None)


def test_each_visitor_has_a_separate_pace():
    first, second = (search_provider.SerperSearch(key, visitor=True) for key in (KEY, OTHER))
    first.pace.learn({'X-RateLimit-Limit': '1, 2000'})
    assert first.pace.limit == 1 and second.pace.limit is None and search_provider.serper_pace.limit is None
    assert len({id(first.pace), id(second.pace), id(search_provider.serper_pace)}) == 3



def test_only_successful_pages_of_a_visitor_are_cached(net):
    provider = search_provider.SerperSearch(KEY, visitor=True)
    net.fail[KEY] = (403, {})
    assert provider.search('x', 'India').status == 'key rejected' and not search_provider.cache.pages
    net.fail[KEY] = (200, {'organic': []})
    assert provider.search('x', 'India').status == 'empty' and not search_provider.cache.pages
    del net.fail[KEY]
    assert provider.search('x', 'India').status == 'ok' and len(search_provider.cache.pages) == 1
    assert KEY not in tree_text(search_provider.cache)


# AI discovery
def test_an_empty_ai_answer_does_not_hide_a_later_one(net, monkeypatch):
    ask = lambda: ai_discovery.ai_listing_urls(['India'], 'Retail', 'Business Listing')
    assert ask() == () and not net.sent
    monkeypatch.setenv('LISTINGFINDER_OPENAI_API_KEY', KEY)
    net.fail[KEY] = (401, {})
    with pytest.raises(requests.HTTPError):
        ask()
    assert not ai_discovery._answers
    del net.fail[KEY]
    assert ask() and KEY not in tree_text(ai_discovery._answers)


# Runs
def test_two_simultaneous_runs_each_send_only_their_own_key(client, net, owner):
    net.delay = 0.03
    results = {}

    def run(key, region):
        results[region] = research(server.app.test_client(), key, regions=[region])
    threads = [Thread(target=run, args=item) for item in ((KEY, 'India'), (OTHER, 'Qatar'))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(40)
    used = {(body['gl'], key) for key, _, body in net.sent}
    assert used == {('in', KEY), ('qa', OTHER)}
    assert results['India'][1] and results['India'][1] != results['Qatar'][1]


def test_a_user_key_run_leaves_the_owners_usage_alone(client, net, owner, monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_SERPER_CREDITS', '1')
    monkeypatch.setenv('LISTINGFINDER_MONTHLY_REQUESTS', '1')
    before = [usage.summary(name) for name in (SERPER, BRAVE)]
    done, _ = research(client, KEY, mode='custom', custom={'target': 60, 'requests': 40})
    assert done['credits_used'] > 1 and [usage.summary(name) for name in (SERPER, BRAVE)] == before
    net.fail[KEY] = (402, {})
    research(client, regions=['Qatar'])
    assert [usage.summary(name) for name in (SERPER, BRAVE)] == before


@pytest.mark.parametrize('failure, said', [((403, {}), 'key rejected'), ((402, {}), 'quota reached')])
def test_a_failed_user_key_never_falls_back_to_the_owner(client, net, owner, failure, said):
    net.fail[KEY] = failure
    done, _ = research(client)
    assert net.keys() == {KEY}
    assert f'Your key for {SERPER}: {said}' in done['notice'] and 'Continued with Free web search' in done['notice']
    assert done['can_continue']



def test_a_finished_run_holds_no_key(client, net):
    done, token = research(client)
    job = server.jobs.jobs[done['run_id']]
    assert not job.active and job.run.providers == [] and job.run.credentials is None and not job.run.sent
    text = tree_text(job)
    assert not any(secret in text for secret in (KEY, token))
    gc.collect()
    held = [item for item in gc.get_objects() if isinstance(item, (search_provider.KeyedSearch, Credentials))
            and KEY in vars(item).values()]
    assert not held


@pytest.mark.parametrize('ending', ['stop', 'fail'])
def test_keys_are_cleared_after_a_stop_or_a_failure_with_searches_under_way(client, net, monkeypatch, ending):
    net.delay = 0.3
    if ending == 'fail':
        monkeypatch.setattr(server.DiscoveryRun, 'take_search', lambda *args: 1 / 0)
    run_id, token = begin(client, headers(KEY))
    job = server.jobs.get(run_id)
    if ending == 'stop':
        wait_for(lambda: net.sent)
        assert client.post(f'/runs/{run_id}/control', json={'action': 'stop'}, headers=headers(token=token)).status_code == 200
    wait_for(lambda: not job.active)
    count = len(net.sent)
    assert KEY not in tree_text(job) and job.run.providers == [] and bool(job.failed) == (ending == 'fail')
    time.sleep(0.5)
    assert len(net.sent) == count  # nothing was sent after the run ended


def test_a_key_never_reaches_storage_logs_stream_exports_or_responses(client, net, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    bodies = []
    # The failures come first: a run that already knows good directories may finish without searching.
    for error in (RuntimeError(f'Bad header {KEY}'), requests.exceptions.InvalidHeader(f'Bad header {KEY}'), None):
        net.error = error
        search_provider.cache.clear()
        response = client.post('/search?stream=1', json=BASIC, headers=headers(KEY))
        bodies.append(response.data)
        run_id = json.loads(response.data.splitlines()[0])['run_id']
        bodies += [client.post(f'/runs/{run_id}/report', json={}).data, client.get(f'/runs/{run_id}/stream').data, client.get('/runs').data, client.get('/api-status').data]
        assert response.headers['X-Run-Token'] not in ''.join(map(str, bodies)) + caplog.text
    with sqlite3.connect(storage.DATABASE) as db:
        saved = '\n'.join(db.iterdump())
        assert '"user_keys": "search"' in saved
    db.close()
    assert 'event=failed kind=RuntimeError' in caplog.text
    assert KEY not in saved and KEY not in caplog.text and not any(KEY.encode() in body for body in bodies)


def restart():
    server.jobs.jobs.clear()
    search_provider.cache.clear()


@pytest.mark.parametrize('restarted', [True, False])
def test_find_more_needs_the_key_and_the_token_every_time(client, net, owner, restarted):
    done, token = research(client, mode='custom', custom={'target': 60, 'requests': 3})
    more = {'continue_run': done['run_id'], 'mode': 'custom', 'custom': {'target': 60, 'requests': 3}}
    count = len(net.sent)
    for sent, code, word in ((headers(token=token), 400, 'Add the key again'), ({'X-Brave-Key': OTHER, 'X-OpenAI-Key': OTHER, 'X-Run-Token': token}, 400, 'Add the key again'),
                             (headers(OTHER), 403, 'Only the browser'), (headers(OTHER, token='wrong-token'), 403, 'Only the browser')):
        if restarted:
            restart()
        refused = client.post('/search?stream=1', json=more, headers=sent)
        assert refused.status_code == code and word in refused.json['error'], refused.json
    assert len(net.sent) == count
    if restarted:
        restart()
    again = client.post('/search?stream=1', json=more, headers=headers(OTHER, token=token))
    assert again.status_code == 200 and again.data and 'X-Run-Token' not in again.headers  # the token is only sent once
    assert net.keys() == {KEY, OTHER} and len(net.sent) > count
    assert client.post(f"/runs/{done['run_id']}/report", json={}).status_code == 200  # viewing and exporting stay open


@pytest.mark.parametrize('mode', ['quick', 'advanced'])
def test_a_visitors_run_never_uses_any_key_of_the_owner(client, net, owner, mode, monkeypatch):
    monkeypatch.setattr(server, 'moz_settings', lambda: ('owner-moz-token', '50'))
    monkeypatch.setattr(authority, 'moz_settings', lambda: ('owner-moz-token', '50'))
    done, token = research(client, mode=mode)
    again = client.post('/search?stream=1', json={'continue_run': done['run_id'], 'mode': 'quick'}, headers=headers(OTHER, token=token))
    assert again.data and net.keys() == {KEY, OTHER}
    assert not any('openai' in url or 'brave' in url or 'moz' in url for _, url, _ in net.sent)


def test_a_visitors_key_turns_off_the_owners_ai_on_an_owner_run(client, net, owner):
    done, _ = research(client, {}, mode='custom', custom={'target': 60, 'requests': 3})
    net.sent.clear()
    again = client.post('/search?stream=1', json={'continue_run': done['run_id'], 'mode': 'deep'}, headers=headers(KEY))
    assert again.data and net.keys() == {KEY}


def test_an_old_openai_only_run_opens_and_exports_but_asks_for_new_research(client, net, owner):
    done, token = research(client)
    with storage.connect() as db:
        text = db.execute('SELECT state FROM research_runs WHERE id=?', (done['run_id'],)).fetchone()[0]
        state = json.loads(text)
        state['run']['fields'].update(user_keys='openai', ai_tried=True, ai_passes=1)
        state['final']['user_keys'] = 'openai'
    for final in (state['final'], None):  # finished, and interrupted before its result was saved
        with storage.connect() as db:
            db.execute('UPDATE research_runs SET state=? WHERE id=?', (json.dumps(dict(state, final=final)), done['run_id']))
        restart()
        net.sent.clear()
        opened = client.get(f"/runs/{done['run_id']}/stream")
        assert json.loads(opened.data.splitlines()[-1])['stage'] == 'complete'
        assert client.post(f"/runs/{done['run_id']}/report", json={}).status_code == 200
        for sent in (headers(KEY, token=token), headers(token=token), {}):
            refused = client.post('/search?stream=1', json={'continue_run': done['run_id'], 'mode': 'quick'}, headers=sent)
            assert refused.status_code == 400 and 'Start new research' in refused.json['error']
        assert not net.sent


def test_a_new_key_replaces_a_rejected_one_on_find_more(client, net):
    net.fail[KEY] = (403, {})
    done, token = research(client)
    more = client.post('/search?stream=1', json={'continue_run': done['run_id'], 'mode': 'quick'}, headers=headers(OTHER, token=token))
    final = json.loads(more.data.splitlines()[-1])
    assert final['credits_used'] and 'key rejected' not in final['notice']


def test_controls_need_the_token(client, net, web):
    fetch = web.fetch
    web.fetch = lambda url, **options: (time.sleep(0.05), fetch(url, **options))[1]
    run_id, token = begin(client, headers(KEY), mode='advanced')
    job = server.jobs.get(run_id)
    for action in ('pause', 'resume', 'stop'):
        for sent in ({}, headers(token='wrong-token'), headers(KEY)):
            assert client.post(f'/runs/{run_id}/control', json={'action': action}, headers=sent).status_code == 403
    assert job.run.control == 'run'
    # A stranger may look, but does not count as someone watching.
    for sent, watching in (({}, 0), (headers(token=token), 1)):
        viewer = client.get(f'/runs/{run_id}/stream', headers=sent, buffered=False)
        next(iter(viewer.response))
        assert job.viewers == watching
        viewer.close()
    assert client.post(f'/runs/{run_id}/control', json={'action': 'stop'}, headers=headers(token=token)).status_code == 200
    wait_for(lambda: not job.active)


@pytest.mark.parametrize('public', [True, False])
def test_a_run_paused_too_long_stops_frees_its_slot_and_forgets_the_keys(client, net, web, monkeypatch, public):
    assert (jobs.PUBLIC_PAUSE_SECONDS, jobs.PRIVATE_PAUSE_SECONDS) == (300, 1800)
    monkeypatch.setattr(server, 'PUBLIC', public)
    monkeypatch.setattr(server, 'PUBLIC_PAUSE_SECONDS' if public else 'PRIVATE_PAUSE_SECONDS', 0.6)
    slots = server.BoundedSemaphore(1)
    monkeypatch.setattr(server, 'public_search_slots', slots)
    fetch = web.fetch
    web.fetch = lambda url, **options: (time.sleep(0.05), fetch(url, **options))[1]
    run_id, token = begin(client, headers(KEY), mode='advanced')
    job = server.jobs.get(run_id)
    wait_for(lambda: job.run.count() >= 2)
    client.post(f'/runs/{run_id}/control', json={'action': 'pause'}, headers=headers(token=token))
    if public:
        busy = client.post('/search?stream=1', json=BASIC, headers=headers(OTHER))
        assert busy.status_code == 503 and not any(OTHER in tree_text(item) for item in server.jobs.jobs.values())
    wait_for(lambda: not job.active)
    assert job.final['stop_reason'] == 'paused' and 'paused for more than' in job.final['message'] and len(job.final['rows']) >= 2
    assert KEY not in tree_text(job) and slots.acquire(blocking=False)


# Owner limits
def test_a_search_key_lifts_only_the_public_request_cap(client, net, monkeypatch):
    monkeypatch.setattr(server, 'PUBLIC', True)
    monkeypatch.setenv('LISTINGFINDER_PUBLIC_RUN_REQUESTS', '5')
    site, mine = (server.requested_limits({'mode': 'exhaustive'}, own) for own in (False, True))
    assert (site.requests, mine.requests) == (5, 400)
    assert (mine.pages, mine.seconds, mine.workers, mine.depth) == (site.pages, site.seconds, site.workers, site.depth) == (1200, 1200, 12, 3)
    monkeypatch.setenv('LISTINGFINDER_SEARCH_BUDGET', '50')
    assert server.requested_limits({'mode': 'exhaustive'}, True).requests == 50
    options = client.get('/research-options').json
    assert options['modes']['deep']['requests'] == 5 and options['own_modes']['deep']['requests'] == 50 and options['most']['own']['requests'] == 50



def test_require_user_key_blocks_every_owner_key(client, net, owner, monkeypatch):
    monkeypatch.setenv('LISTINGFINDER_REQUIRE_USER_KEY', '1')
    research(client, {})
    assert not net.sent
    assert client.post('/api-test').status_code == 403
    options = client.get('/research-options').json
    assert options['provider'] == '' and options['require_user_key'] and not client.get('/api-status').json['configured']
    done, _ = research(client, KEY)
    assert net.keys() == {KEY} and done['credits_used']


def test_without_a_user_key_everything_works_as_before(client, net, owner):
    done, token = research(client, {})
    assert net.keys() <= set(OWNER.values()) and 'owner-serper-key-1' in net.keys()
    assert token == '' and done['user_keys'] == '' and usage.summary(SERPER)['used'] == done['credits_used'] > 0
    more = client.post('/search?stream=1', json={'continue_run': done['run_id']})
    assert more.status_code == 200 and more.data
    assert client.post('/api-test').json['ok']


# Connection tests
def ask(client, sent):
    return client.post('/api-test', headers=sent)


def test_the_public_test_needs_the_visitors_own_key(client, net, owner, monkeypatch):
    monkeypatch.setattr(server, 'PUBLIC', True)
    assert ask(client, {}).status_code == 403 and not net.sent
    for old in ('X-Brave-Key', 'X-OpenAI-Key'):
        assert ask(client, {old: KEY}).status_code == 403 and not net.sent
    net.fail[KEY] = (200, {'organic': [], 'credits': 1, 'balance': 2499})
    found = ask(client, headers(KEY))
    assert found.json['status'] == 'working' and found.json['balance'] == 2499 and found.headers['Cache-Control'] == 'no-store'
    assert net.keys() == {KEY} and usage.summary(SERPER)['total_requests'] == 0


@pytest.mark.parametrize('failure, status', [((403, {}), 'rejected'), ((402, {}), 'empty'), ((500, {}), '')])
def test_a_bad_key_never_looks_valid(client, net, failure, status):
    assert ask(client, headers(KEY)).json['status'] == 'working'
    net.fail[KEY] = failure
    reply = ask(client, headers(KEY)).json
    assert reply['status'] == status and not reply['ok']



def test_an_error_during_a_test_does_not_show_the_key(client, net, caplog):
    net.error = RuntimeError(f'Bad header {KEY}')
    reply = ask(client, headers(KEY))
    assert reply.status_code == 200 and KEY not in reply.text
    assert 'key-test-failed' in caplog.text and KEY not in caplog.text


def test_one_visitors_test_limit_does_not_block_another(client, net, monkeypatch):
    limit = credentials.TestLimit(per_key=2, everyone=5, seconds=60)
    monkeypatch.setattr(server, 'test_limit', limit)
    assert [ask(client, headers(KEY)).status_code for _ in range(4)] == [200, 200, 429, 429]
    assert ask(client, headers(OTHER)).status_code == 200
    assert KEY not in tree_text(limit) and KEY.encode() not in b''.join(name for _, name in limit.recent)
    assert [ask(client, headers(f'another-made-up-key-{number}')).status_code for number in range(3)] == [200, 200, 429]
    clock = time.monotonic() + 61
    monkeypatch.setattr(credentials, 'monotonic', lambda: clock)
    assert ask(client, headers(KEY)).status_code == 200 and len(limit.recent) == 1


# Connection and page safety
@pytest.mark.parametrize('sent, address, allowed', [
    ({'X-Forwarded-Proto': 'https'}, '10.0.0.1', True), ({'X-Forwarded-Proto': 'https, https'}, '10.0.0.1', True),
    ({'X-Forwarded-Proto': 'http'}, '10.0.0.1', False), ({'X-Forwarded-Proto': 'https,http'}, '10.0.0.1', False),
    ({'X-Forwarded-Proto': 'http'}, '127.0.0.1', False), ({}, '10.0.0.1', False), ({}, '127.0.0.1', True),
    ({'Host': 'listingfinder.example'}, '127.0.0.1', False)])
def test_a_hosted_site_takes_keys_only_over_https(client, net, monkeypatch, caplog, sent, address, allowed):
    monkeypatch.setattr(server, 'HOSTED', True)
    monkeypatch.setattr(server, 'PUBLIC', True)
    for path, body in (('/api-test', None), ('/search?stream=1', BASIC)):
        reply = client.post(path, json=body, headers=headers(KEY) | sent, environ_base={'REMOTE_ADDR': address})
        assert reply.status_code == (200 if allowed else 400) and reply.data
        if not allowed:
            assert 'could not confirm a secure connection, so your key was not used' in reply.json['error']
    assert bool(net.sent) == allowed and KEY not in caplog.text and ('insecure-key-refused' in caplog.text) == (not allowed)


def test_the_page_offers_only_a_serper_key(client, owner):
    page, script = client.get('/').text, client.get('/research.js').text
    assert 'brave' not in page.casefold() and 'openai' not in page.casefold()
    assert 'X-Serper-Key' in script and not [word for word in ('X-Brave-Key', 'X-OpenAI-Key', 'search.brave.com', 'platform.openai.com') if word in script]


def test_a_backup_provider_is_not_named_in_a_result(client, net, owner):
    net.fail['owner-serper-key-1'] = (402, {})
    done, _ = research(client, {})
    assert 'Continued with Backup search' in done['notice'] and 'Brave' not in done['notice']


def test_page_has_a_strict_policy_and_nothing_inline(client):
    page = client.get('/')
    policy = page.headers['Content-Security-Policy']
    assert "script-src 'self'" in policy and 'unsafe' not in policy
    assert not [mark for mark in ('<style', ' style=', ' onclick=', ' onload=', 'javascript:') if mark in page.text]
    assert page.text.count('<script') == page.text.count('<script src="/')
    script = client.get('/research.js').text + client.get('/browser-history.js').text
    assert not [mark for mark in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(') if mark in script]
    assert not [name for name in page.headers.keys() if name.lower().startswith('access-control')]
    assert client.get('/locations').headers.get('Cache-Control') != 'no-store'
    assert client.get('/locations', headers=headers(KEY)).headers['Cache-Control'] == 'no-store'

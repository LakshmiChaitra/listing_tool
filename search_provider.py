"""Search adapters. Each returns one page of web hits and a plain status, and never raises."""
import os
import random
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from threading import Lock
from time import monotonic, sleep

import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

import usage
from regional_search import provider_locale
from settings import decimal

OK, EMPTY, ERROR, TIMEOUT, RATE_LIMITED, QUOTA, DENIED, NO_BUDGET = (
    'ok', 'empty', 'error', 'timeout', 'rate limited', 'quota reached', 'key rejected', 'budget reached')
# These will not recover during a run, so the run moves to the next provider at once.
FINAL = {QUOTA, DENIED}
CACHE_SECONDS, CACHE_PAGES = 3600, 600


@dataclass
class SearchPage:
    hits: list = field(default_factory=list)
    status: str = EMPTY
    more: bool = False
    calls: int = 1
    billed: int = 0


def usable_hits(results, address):
    return [{'href': hit[address], 'title': hit.get('title') or '', 'body': hit.get('description') or hit.get('body') or ''}
            for hit in results
            if isinstance(hit, dict) and isinstance(hit.get(address), str)
            and hit[address].startswith(('https://', 'http://')) and '/aclick?' not in hit[address]]


def always():
    return True


class PageCache:
    """Keep recent result pages in memory only, so repeating a search soon afterwards costs nothing."""

    def __init__(self):
        self.pages, self.lock = OrderedDict(), Lock()

    def get(self, key):
        with self.lock:
            stored = self.pages.get(key)
            if stored and monotonic() - stored[0] < CACHE_SECONDS:
                return replace(stored[1], calls=0, billed=0)
            self.pages.pop(key, None)

    def put(self, key, page):
        with self.lock:
            self.pages[key] = monotonic(), page
            while len(self.pages) > CACHE_PAGES:
                self.pages.popitem(last=False)

    def clear(self):
        with self.lock:
            self.pages.clear()


class Pace:
    """Space requests evenly below the plan's per-second limit."""

    def __init__(self):
        self.limit, self.next, self.lock = None, 0.0, Lock()

    def wait(self):
        rate = max(0.5, decimal('LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND', 10))
        with self.lock:
            rate = min(rate, self.limit or rate)
            now = monotonic()
            start = max(now, self.next)
            self.next = start + 1 / rate
        if start > now:
            sleep(start - now)

    def learn(self, headers):
        """X-RateLimit-Limit lists the per-second limit first."""
        try:
            self.limit = max(1.0, float(str(headers.get('X-RateLimit-Limit', '')).split(',')[0]))
        except ValueError:
            pass


cache, pace = PageCache(), Pace()


class BraveSearch:
    """https://api-dashboard.search.brave.com/api-reference/web/search/get"""
    name = 'Brave Search API'
    paid = True
    max_page = 10
    parallel = 6
    ENDPOINT = 'https://api.search.brave.com/res/v1/web/search'
    COUNTRIES = set('AR AU AT BE BR CA CL DK FI FR DE GR HK IN ID IT JP KR MY MX NL NZ NO CN PL PT PH '
                    'RU SA ZA ES SE CH TW TR GB US'.split())
    LANGUAGES = {'pt': 'pt-pt', 'zh': 'zh-hans', 'tzh': 'zh-hant', 'jp': 'jp', 'kr': 'ko', 'no': 'nb'}
    ATTEMPTS = 4
    LONGEST_WAIT = 8

    def __init__(self, key):
        self.key = key

    def locale(self, region, query):
        country, _, language = provider_locale(region, query).partition('-')
        country = {'uk': 'GB'}.get(country, country.upper())
        language = 'en' if language == 'wt' else self.LANGUAGES.get(language, language)
        if country == 'BR':
            language = 'pt-br'
        if query.isascii():
            # Local-language results for an English query drop the English pages it asks for.
            language = 'en'
        return (country if country in self.COUNTRIES else 'ALL'), language

    def search(self, query, region, page=1, permit=always):
        """Fetch one page. `permit` is asked before every request, so retries stay inside the budget too."""
        country, language = self.locale(region, query)
        query = ' '.join(query.split()[:75])[:600]
        key = (query.casefold(), country, language, page)
        if stored := cache.get(key):
            return stored
        params = {'q': query, 'count': 20, 'offset': page - 1, 'country': country, 'search_lang': language,
                  'result_filter': 'web', 'text_decorations': 'false'}
        status = ERROR
        for attempt in range(self.ATTEMPTS):
            if not permit():
                return SearchPage(status=status if attempt else NO_BUDGET, calls=attempt)
            if not usage.reserve(self.name):
                return SearchPage(status=QUOTA, calls=attempt)
            pace.wait()
            result, delay = self.request(params, page)
            usage.finish(self.name, result.status, result.billed)
            result.calls = attempt + 1
            if delay is None:
                if result.status in (OK, EMPTY):
                    cache.put(key, result)
                return result
            status = result.status
            if attempt + 1 < self.ATTEMPTS:
                sleep(delay * 2 ** attempt + random.uniform(0, 0.2))
        return SearchPage(status=status, calls=self.ATTEMPTS)

    def request(self, params, page):
        """Return a page, plus the wait before a retry when the failure looks temporary."""
        try:
            response = requests.get(self.ENDPOINT, params=params, timeout=(4, 12),
                                    headers={'X-Subscription-Token': self.key, 'Accept': 'application/json'})
        except requests.Timeout:
            return SearchPage(status=TIMEOUT), 0.5
        except requests.RequestException:
            return SearchPage(status=ERROR), 0.5
        pace.learn(response.headers)
        try:
            data = response.json()
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        if response.status_code == 200:
            hits = usable_hits((data.get('web') or {}).get('results') or [], 'url')
            more = bool((data.get('query') or {}).get('more_results_available'))
            return SearchPage(hits, OK if hits else EMPTY, more and page < self.max_page, billed=1), None
        error = data.get('error')
        code = error.get('code', '') if isinstance(error, dict) else ''
        if response.status_code == 402 or code == 'QUOTA_LIMITED':
            return SearchPage(status=QUOTA), None
        if response.status_code in (401, 403, 404) or code == 'SUBSCRIPTION_TOKEN_INVALID':
            return SearchPage(status=DENIED), None
        if response.status_code == 429:
            return SearchPage(status=RATE_LIMITED), self.retry_delay(response.headers)
        return SearchPage(status=ERROR), 0.5 if response.status_code >= 500 else None

    def retry_delay(self, headers):
        """Seconds the provider asks for, or None when that is too long for a live search."""
        value = headers.get('Retry-After') or headers.get('X-RateLimit-Reset', '1').split(',')[0]
        try:
            delay = max(1.0, float(value))
        except ValueError:
            delay = 1.0
        return delay if delay <= self.LONGEST_WAIT else None


class FreeWebSearch:
    """Public engines through ddgs. They often answer automated searches with an empty page."""
    name = 'Free web search'
    paid = False
    max_page = 3
    parallel = 4
    ATTEMPTS = ('duckduckgo,brave,yahoo', 'yahoo,startpage,mojeek')

    def search(self, query, region, page=1, permit=always):
        status, calls = EMPTY, 0
        for attempt, backend in enumerate(self.ATTEMPTS):
            if not permit():
                return SearchPage(status=status if attempt else NO_BUDGET, calls=calls)
            calls += 1
            locale = provider_locale(region, query) if not attempt else 'wt-wt'
            try:
                hits = usable_hits(DDGS(timeout=5).text(query, max_results=20, backend=backend, page=page,
                                                        region=locale), 'href')
            except TimeoutException:
                status = TIMEOUT
                continue
            except DDGSException as error:
                status = EMPTY if str(error) == 'No results found.' else ERROR
                continue
            except Exception:  # ddgs parsers can raise anything when an engine changes its markup.
                status = ERROR
                continue
            if hits:
                return SearchPage(hits, OK, page < self.max_page, calls)
        return SearchPage(status=status, calls=calls)


def brave_key():
    return os.getenv('LISTINGFINDER_BRAVE_API_KEY', '').strip()


def configured_providers():
    """Brave first when its key is set. The free engines stay as a fallback."""
    key = brave_key()
    return [*([BraveSearch(key)] if key else []), FreeWebSearch()]

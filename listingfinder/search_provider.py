"""Search adapters. Each returns one page of web hits and a plain status, and never raises."""
import hashlib
import json
import logging
import os
import random
import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from threading import Lock
from time import monotonic, sleep

import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from listingfinder import storage
from listingfinder import usage
from listingfinder.credentials import owner_keys_allowed
from listingfinder.regional_search import provider_locale
from listingfinder.settings import BRAVE, SERPER, decimal, positive

log = logging.getLogger('listingfinder.search')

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
    related: list = field(default_factory=list)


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


class SavedPages:
    """Keep Serper result pages on disk for a few days, so repeating or resuming a search does not spend credits again."""

    def hours(self):
        value = os.getenv('LISTINGFINDER_SERPER_CACHE_HOURS', '').strip()
        return min(int(value), 720) if value.isdigit() else 72

    def get(self, key):
        if not self.hours():
            return None
        oldest = (datetime.now(timezone.utc) - timedelta(hours=self.hours())).isoformat()
        try:
            with storage.connect() as db:
                row = db.execute('SELECT page FROM search_pages WHERE id=? AND saved>?', (self.name(key), oldest)).fetchone()
            return replace(SearchPage(**json.loads(row[0])), calls=0, billed=0) if row else None
        except Exception as error:  # A damaged cache must never stop a search.
            log.warning('event=cache-read-failed kind=%s', type(error).__name__)
            return None

    def put(self, key, page):
        if not self.hours():
            return
        now = datetime.now(timezone.utc)
        try:
            with storage.connect() as db:
                db.execute('DELETE FROM search_pages WHERE saved<?', ((now - timedelta(hours=self.hours())).isoformat(),))
                db.execute('INSERT INTO search_pages VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET saved=excluded.saved, page=excluded.page',
                           (self.name(key), now.isoformat(), json.dumps(asdict(page))))
        except Exception as error:
            log.warning('event=cache-write-failed kind=%s', type(error).__name__)

    @staticmethod
    def name(key):
        return hashlib.sha256(json.dumps(key).encode()).hexdigest()


class Pace:
    """Space requests evenly below the plan's per-second limit."""

    def __init__(self, setting, default):
        self.setting, self.default = setting, default
        self.limit, self.next, self.lock = None, 0.0, Lock()

    def wait(self):
        rate = max(0.5, decimal(self.setting, self.default)) if self.setting else self.default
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


cache, saved_pages = PageCache(), SavedPages()
pace = Pace('LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND', 10)
serper_pace = Pace('LISTINGFINDER_SERPER_REQUESTS_PER_SECOND', 5)


class KeyedSearch:
    """Budgets, usage records, pacing and retries that every provider with a key shares."""
    paid = True
    max_page = 10
    parallel = 6
    credits = 1
    ATTEMPTS = 4
    LONGEST_WAIT = 8
    pace = pace
    DEFAULT_RATE = 10

    def __init__(self, key, visitor=False):
        """A visitor's own key keeps its own pace, and never touches the owner's usage record."""
        self.key, self.visitor, self.open = key, visitor, True
        if visitor:
            self.pace = Pace('', self.DEFAULT_RATE)

    def __repr__(self):
        return f'<{type(self).__name__}>'

    def close(self):
        """Let no further request start. A request already sent may still finish."""
        self.open = False

    def keep(self, result):
        """Whether to cache a page. From a visitor's key, only pages with results are shared."""
        return result.status == OK or result.status == EMPTY and not self.visitor

    def fetch(self, params, page, permit):
        """Send one search. `permit` is asked before every request, so retries stay inside the budget too."""
        status = ERROR
        for attempt in range(self.ATTEMPTS):
            if not self.open or not permit():
                return SearchPage(status=status if attempt else NO_BUDGET, calls=attempt * self.credits)
            if not self.visitor and not usage.reserve(self.name, self.credits):
                return SearchPage(status=QUOTA, calls=attempt * self.credits)
            self.pace.wait()
            result, delay = self.request(params, page)
            if not self.visitor:
                usage.finish(self.name, result.status, result.billed, self.credits)
            result.calls = (attempt + 1) * self.credits
            if delay is None:
                return result
            status = result.status
            if delay and attempt + 1 < self.ATTEMPTS:
                sleep(delay * 2 ** attempt + random.uniform(0, 0.2))
        return SearchPage(status=status, calls=self.ATTEMPTS * self.credits)

    def retry_delay(self, headers):
        """Seconds the provider asks for, or None when that is too long for a live search."""
        value = headers.get('Retry-After') or headers.get('X-RateLimit-Reset', '1').split(',')[0]
        try:
            delay = max(1.0, float(value))
        except ValueError:
            delay = 1.0
        return delay if delay <= self.LONGEST_WAIT else None


def read_json(response):
    try:
        data = response.json()
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


SUBMIT_LINK = re.compile(r'\b(?:add|submit|list|register|claim|post)\b.{0,25}\b(?:business|company|listing|site|website|article|supplier)\b|\bget listed\b|\bwrite for us\b', re.I)
OPERATORS = re.compile(r'-?\b(?:site|intitle|inurl|intext|allintitle|allinurl):(?:"[^"]*"|\S+)|\bOR\b|(?<!\S)-\S+', re.I)


class SerperSearch(KeyedSearch):
    """Google results through https://serper.dev. One credit buys a page of up to 10 results."""
    name = SERPER
    ENDPOINT = 'https://google.serper.dev/search'
    ACCOUNT = 'https://google.serper.dev/account'
    LANGUAGES = {'jp': 'ja', 'kr': 'ko', 'zh': 'zh-cn', 'tzh': 'zh-tw'}
    pace = serper_pace
    DEFAULT_RATE = 5

    def __init__(self, key, visitor=False):
        super().__init__(key, visitor)
        # Google may cap a page at 10 results, so larger pages are only used when the owner asks for them.
        self.results = 10 if visitor else max(10, positive('LISTINGFINDER_SERPER_RESULTS', 10, 100))
        self.credits = 1 if self.results <= 10 else 2
        self.refused_places, self.simple = set(), False

    def locale(self, region, query):
        country, _, language = provider_locale(region, query).partition('-')
        country = {'uk': 'gb', 'wt': ''}.get(country, country)
        return country, 'en' if query.isascii() or language == 'wt' else self.LANGUAGES.get(language, language)

    def search(self, query, region, page=1, permit=always):
        country, language = self.locale(region, query)
        query = ' '.join(query.split())[:400]
        place = region.replace('USA', 'United States') if ', ' in region else ''
        key = ('serper', query.casefold(), country, language, place, self.results, page)
        if stored := cache.get(key) or saved_pages.get(key):
            return stored
        body = {'q': self.plain(query) if self.simple else query, 'hl': language, 'num': self.results, 'page': page}
        if country:
            body['gl'] = country
        if place and place not in self.refused_places:
            body['location'] = place
        result = self.fetch(body, page, permit)
        if self.keep(result):
            cache.put(key, result)
            saved_pages.put(key, result)
        return result

    @staticmethod
    def plain(query):
        return ' '.join(OPERATORS.sub(' ', query).replace('"', ' ').split())

    def request(self, body, page):
        """Return a page, plus the wait before a retry when another try may work."""
        try:
            response = requests.post(self.ENDPOINT, json=body, timeout=(4, 15),
                                     headers={'X-API-KEY': self.key, 'Content-Type': 'application/json'})
        except requests.Timeout:
            return SearchPage(status=TIMEOUT), 0.5
        except requests.RequestException:
            return SearchPage(status=ERROR), 0.5
        data, code = read_json(response), response.status_code
        if code == 200:
            return self.read(data, page), None
        message = str(data.get('message') or '').casefold()
        if code == 402 or 'credit' in message:
            return SearchPage(status=QUOTA), None
        if code in (401, 403):
            return SearchPage(status=DENIED), None
        if code == 429:
            return SearchPage(status=RATE_LIMITED), self.retry_delay(response.headers)
        if code == 400:
            # Serper does not publish which places and query patterns a plan accepts, so drop the likely cause and try again.
            simpler = self.plain(body['q'])
            if simpler and simpler != body['q'] and ('allowed' in message or 'location' not in body):
                self.simple = self.simple or 'allowed' in message
                body['q'] = simpler
                return SearchPage(status=ERROR), 0
            if 'location' in body:
                self.refused_places.add(body.pop('location'))
                return SearchPage(status=ERROR), 0
        return SearchPage(status=ERROR), 0.5 if code >= 500 else None

    def read(self, data, page):
        organic = [item for item in data.get('organic') or [] if isinstance(item, dict)]
        hits = usable_hits([dict(item, body=item.get('snippet')) for item in organic], 'link')
        more = len(hits) >= 0.7 * min(self.results, 10) and page < self.max_page
        # Google sometimes shows a site's own "Add your business" link below its result.
        links = [link for item in organic for link in item.get('sitelinks') or [] if isinstance(link, dict)]
        hits += usable_hits([link for link in links if SUBMIT_LINK.search(str(link.get('title') or ''))], 'link')
        spent = data.get('credits')
        billed = spent if isinstance(spent, int) and not isinstance(spent, bool) and 0 <= spent <= 100 else self.credits
        related = [str(item.get('query') or '')[:120] for item in data.get('relatedSearches') or [] if isinstance(item, dict)]
        return SearchPage(hits, OK if hits else EMPTY, more, billed=billed, related=[text for text in related if text])

    def balance(self):
        """Credits Serper reports for the account, or None when it does not say."""
        try:
            response = requests.get(self.ACCOUNT, timeout=(4, 8), headers={'X-API-KEY': self.key})
        except requests.RequestException:
            return None
        value = read_json(response).get('balance') if response.status_code == 200 else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None


class BraveSearch(KeyedSearch):
    """https://api-dashboard.search.brave.com/api-reference/web/search/get"""
    name = BRAVE
    ENDPOINT = 'https://api.search.brave.com/res/v1/web/search'
    COUNTRIES = set('AR AU AT BE BR CA CL DK FI FR DE GR HK IN ID IT JP KR MY MX NL NZ NO CN PL PT PH '
                    'RU SA ZA ES SE CH TW TR GB US'.split())
    LANGUAGES = {'pt': 'pt-pt', 'zh': 'zh-hans', 'tzh': 'zh-hant', 'jp': 'jp', 'kr': 'ko', 'no': 'nb'}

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
        result = self.fetch(params, page, permit)
        if self.keep(result):
            cache.put(key, result)
        return result

    def request(self, params, page):
        """Return a page, plus the wait before a retry when the failure looks temporary."""
        try:
            response = requests.get(self.ENDPOINT, params=params, timeout=(4, 12),
                                    headers={'X-Subscription-Token': self.key, 'Accept': 'application/json'})
        except requests.Timeout:
            return SearchPage(status=TIMEOUT), 0.5
        except requests.RequestException:
            return SearchPage(status=ERROR), 0.5
        self.pace.learn(response.headers)
        data = read_json(response)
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


KEYED = ((SerperSearch, 'LISTINGFINDER_SERPER_API_KEY'), (BraveSearch, 'LISTINGFINDER_BRAVE_API_KEY'))


def keyed_providers(credentials=None):
    """Providers whose key is set, in the order they are used. A visitor's Serper key replaces all of the owner's keys."""
    if credentials and credentials.kind:
        return [SerperSearch(credentials.serper, visitor=True)]
    if not owner_keys_allowed():
        return []
    return [build(key) for build, name in KEYED if (key := os.getenv(name, '').strip())]


def configured_providers(credentials=None):
    """Serper first, then Brave when its optional key is set. The free engines stay as a fallback."""
    return [*keyed_providers(credentials), FreeWebSearch()]

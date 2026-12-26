"""Search adapters. Each returns one page of web hits and a plain status, and never raises."""
import os
from dataclasses import dataclass, field
from time import sleep

import requests
from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from regional_search import provider_locale

OK, EMPTY, ERROR, TIMEOUT, RATE_LIMITED, QUOTA, DENIED = (
    'ok', 'empty', 'error', 'timeout', 'rate limited', 'quota reached', 'key rejected')
# These will not recover during a run, so the run moves to the next provider at once.
FINAL = {RATE_LIMITED, QUOTA, DENIED}


@dataclass
class SearchPage:
    hits: list = field(default_factory=list)
    status: str = EMPTY
    more: bool = False
    calls: int = 1


def usable_hits(results, address):
    return [{'href': hit[address], 'title': hit.get('title') or '', 'body': hit.get('description') or hit.get('body') or ''}
            for hit in results
            if isinstance(hit, dict) and isinstance(hit.get(address), str)
            and hit[address].startswith(('https://', 'http://')) and '/aclick?' not in hit[address]]


class BraveSearch:
    """https://api-dashboard.search.brave.com/api-reference/web/search/get"""
    name = 'Brave Search API'
    max_page = 10
    parallel = 4
    ENDPOINT = 'https://api.search.brave.com/res/v1/web/search'
    COUNTRIES = set('AR AU AT BE BR CA CL DK FI FR DE GR HK IN ID IT JP KR MY MX NL NZ NO CN PL PT PH '
                    'RU SA ZA ES SE CH TW TR GB US'.split())
    LANGUAGES = {'pt': 'pt-pt', 'zh': 'zh-hans', 'tzh': 'zh-hant', 'jp': 'jp', 'kr': 'ko', 'no': 'nb'}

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

    def search(self, query, region, page=1):
        country, language = self.locale(region, query)
        params = {'q': query[:600], 'count': 20, 'offset': page - 1, 'country': country,
                  'search_lang': language, 'result_filter': 'web'}
        for attempt in (1, 2):
            try:
                response = requests.get(self.ENDPOINT, params=params, timeout=(4, 10),
                                        headers={'X-Subscription-Token': self.key, 'Accept': 'application/json'})
            except requests.Timeout:
                return SearchPage(status=TIMEOUT, calls=attempt)
            except requests.RequestException:
                return SearchPage(status=ERROR, calls=attempt)
            try:
                data = response.json()
            except ValueError:
                data = {}
            data = data if isinstance(data, dict) else {}
            if response.status_code == 200:
                web = data.get('web') or {}
                hits = usable_hits(web.get('results') or [], 'url')
                more = bool((data.get('query') or {}).get('more_results_available'))
                return SearchPage(hits, OK if hits else EMPTY, more and page < self.max_page, attempt)
            code = (data.get('error') or {}).get('code', '')
            if response.status_code == 402 or code == 'QUOTA_LIMITED':
                return SearchPage(status=QUOTA, calls=attempt)
            if response.status_code in (401, 403, 404) or code == 'SUBSCRIPTION_TOKEN_INVALID':
                return SearchPage(status=DENIED, calls=attempt)
            if response.status_code != 429:
                return SearchPage(status=ERROR, calls=attempt)
            delay = self.retry_delay(response.headers)
            if attempt == 2 or delay is None:
                return SearchPage(status=RATE_LIMITED, calls=attempt)
            sleep(delay)

    @staticmethod
    def retry_delay(headers):
        """Seconds the provider asks for, or None when that is too long for a live search."""
        value = headers.get('Retry-After') or headers.get('X-RateLimit-Reset', '1').split(',')[0]
        try:
            delay = max(1.0, float(value))
        except ValueError:
            delay = 1.0
        return delay if delay <= 8 else None


class FreeWebSearch:
    """Public engines through ddgs. They often answer automated searches with an empty page."""
    name = 'Free web search'
    max_page = 3
    parallel = 4
    ATTEMPTS = ('duckduckgo,brave,yahoo', 'yahoo,startpage,mojeek')

    def search(self, query, region, page=1):
        status = EMPTY
        for attempt, backend in enumerate(self.ATTEMPTS, 1):
            locale = provider_locale(region, query) if attempt == 1 else 'wt-wt'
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
                return SearchPage(hits, OK, page < self.max_page, attempt)
        return SearchPage(status=status, calls=len(self.ATTEMPTS))


def configured_providers():
    key = os.getenv('LISTINGFINDER_BRAVE_API_KEY', '').strip()
    return [*([BraveSearch(key)] if key else []), FreeWebSearch()]

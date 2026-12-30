"""An offline web: publishers, a roundup and a paginated search provider. Nothing here is a real result."""
from email.message import Message
from unittest.mock import patch
from urllib.parse import urlsplit

from listingfinder import discovery
from listingfinder import pricing
from listingfinder import public_web
from listingfinder.public_web import PageUnavailable
from listingfinder.search_provider import EMPTY, NO_BUDGET, OK, SearchPage

FORM = '<form><input name="company_name"><input name="website"><button>Add your business</button></form>'
WORLD = 'We list businesses from around the world in all industries.'


def listing_page(extra='Free business listing.', heading='Global business directory', place=WORLD):
    return f'<html><title>{heading}</title><h1>{heading}</h1><p>{place} {extra}</p>{FORM}</html>'


class FakeWeb:
    def __init__(self):
        self.pages, self.redirects, self.reads = {}, {}, []

    def fetch(self, url, *, complete_html=False):
        self.reads.append(url)
        url = self.redirects.get(url, url)
        page = self.pages.get(url)
        if isinstance(page, int):
            raise PageUnavailable(f'Website returned HTTP {page}.', page)
        if page is None:
            raise PageUnavailable('Website returned HTTP 404.', 404)
        headers = Message()
        headers['Content-Type'] = 'text/plain' if url.endswith('robots.txt') else 'text/html; charset=utf-8'
        return page.encode(), url, headers


class FakeSearch:
    name, max_page, parallel = 'Mock search', 10, 4

    def __init__(self, urls=(), per_page=20, status=None, paid=False):
        self.paid = paid
        self.urls, self.per_page, self.status, self.requests = list(urls), per_page, status, []

    def search(self, query, region, page=1, permit=lambda: True):
        if not permit():
            return SearchPage(status=NO_BUDGET, calls=0)
        self.requests.append((query, region, page))
        if self.status:
            return SearchPage(status=self.status)
        billed = int(self.paid)
        batch = self.urls[(page - 1) * self.per_page:page * self.per_page]
        hits = [{'href': url, 'title': f'{urlsplit(url).hostname} business directory', 'body': 'Add your business'}
                for url in batch]
        return SearchPage(hits, OK if hits else EMPTY, len(self.urls) > page * self.per_page, billed=billed)


def publishers(web, count, **options):
    urls = []
    for number in range(count):
        url = f'https://directory{number:03}.com/add-business'
        web.pages[url] = listing_page(**options)
        urls.append(url)
    return urls


def install(web, providers):
    public_web.robots_rules.cache_clear()
    public_web.recent_pages.clear()
    patches = [patch.object(public_web, 'fetch_document', web.fetch), patch.object(pricing, 'fetch_document', web.fetch),
               patch.object(discovery, 'configured_providers', lambda credentials=None: list(providers)),
               patch.object(discovery, 'ai_search_enabled', lambda: False)]
    for item in patches:
        item.start()
    return patches

"""Fetch bounded HTTP(S) responses from public addresses only."""
import http.client
import ipaddress
import re
import socket
from collections import OrderedDict
from functools import lru_cache
from threading import Lock
from time import monotonic, sleep
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

from requests import RequestException
from requests.utils import requote_uri

REDIRECTS = {301, 302, 303, 307, 308}
MAX_BYTES = 1_500_000
MAX_SECONDS = 15
AGENT = 'ListingFinder'
# Leave this many seconds between two requests to one website, or longer when its robots.txt asks for it.
HOST_INTERVAL = 0.4
LONGEST_CRAWL_DELAY = 6
CACHE_BYTES, CACHE_SECONDS = 40_000_000, 900


class RobotsRules:
    """Read robots.txt as RFC 9309 describes: groups for one agent are combined, the longest rule wins, and * and $ work.
    Python's own parser stops at the first rule that matches and skips repeated groups, so it allowed pages publishers had closed."""

    def __init__(self, text):
        self.groups, self.delays, agents, reading = {}, {}, [], False
        for line in text.splitlines():
            name, separator, value = line.partition('#')[0].partition(':')
            name, value = name.strip().lstrip('\ufeff').lower(), value.strip()
            if not separator:
                continue
            if name == 'user-agent':
                agents = [*agents, value.lower()] if reading else [value.lower()]
                reading = True
                self.groups.setdefault(value.lower(), [])
                continue
            if name in ('allow', 'disallow', 'crawl-delay'):
                reading = False
            for agent in agents:
                if name in ('allow', 'disallow') and value:
                    self.groups[agent].append((name == 'allow', value))
                elif name == 'crawl-delay':
                    self.delays.setdefault(agent, value)

    def group(self, agent):
        return agent.lower() if agent.lower() in self.groups else '*'

    def can_fetch(self, agent, url):
        page = urlsplit(url)
        path = unquote(page.path or '/') + (f'?{page.query}' if page.query else '')
        matched = [(len(rule), allowed) for allowed, rule in self.groups.get(self.group(agent), ()) if self.matches(rule, path)]
        return max(matched)[1] if matched else True

    def crawl_delay(self, agent):
        return self.delays.get(self.group(agent))

    @staticmethod
    def matches(rule, path):
        ends = rule.endswith('$')
        pattern = '.*'.join(re.escape(part) for part in re.sub(r'\*+', '*', unquote(rule[:-1] if ends else rule)).split('*'))
        return bool(re.match(pattern + ('$' if ends else ''), path))


class PageUnavailable(RequestException):
    """The site answered, but refused or no longer has the page."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def public_ip(host, port):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips = list(dict.fromkeys(info[4][0] for info in addresses))
    for address in ips:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise RequestException('The website resolves to a non-public address.')
    if not ips:
        raise RequestException('The website did not resolve.')
    return min(ips, key=lambda address: ':' in address)


def fetch_html(url):
    data, final, _ = fetch_document(url)
    return data, final


@lru_cache(maxsize=2048)
def robots_rules(origin):
    try:
        data, _, _ = fetch_document(origin + '/robots.txt')
    except RequestException:
        return None
    return RobotsRules(data.decode('utf-8', 'replace'))


class RecentPages:
    """Reuse a page read a few minutes ago instead of asking the publisher again."""

    def __init__(self):
        self.pages, self.size, self.lock = OrderedDict(), 0, Lock()

    def get(self, url):
        with self.lock:
            stored = self.pages.get(url)
            return stored[1] if stored and monotonic() - stored[0] < CACHE_SECONDS else None

    def put(self, url, page):
        with self.lock:
            if url in self.pages:
                self.size -= len(self.pages.pop(url)[1][0])
            self.pages[url] = monotonic(), page
            self.size += len(page[0])
            while self.size > CACHE_BYTES:
                self.size -= len(self.pages.popitem(last=False)[1][1][0])

    def clear(self):
        with self.lock:
            self.pages.clear()
            self.size = 0


recent_pages = RecentPages()
_next_visit, _visits = {}, Lock()


def take_turn(host, delay=0):
    """Space out requests to one host across all threads."""
    gap = max(HOST_INTERVAL, min(delay or 0, LONGEST_CRAWL_DELAY))
    with _visits:
        now = monotonic()
        start = max(now, _next_visit.get(host, 0))
        _next_visit[host] = start + gap
        if len(_next_visit) > 5000:
            for name in [name for name, ready in _next_visit.items() if ready < now]:
                del _next_visit[name]
    if start > now:
        sleep(start - now)


def require_permission(url):
    """Raise when the publisher's robots.txt keeps automated tools out, and wait for this host's turn."""
    page = urlsplit(url)
    rules = robots_rules(f'{page.scheme}://{page.netloc}')
    if rules and not rules.can_fetch(AGENT, url):
        raise PageUnavailable('The publisher asks automated tools not to read this page.', 'robots')
    try:
        delay = float(rules.crawl_delay(AGENT) or 0) if rules else 0
    except (TypeError, ValueError):
        delay = 0
    take_turn(page.netloc.lower(), delay)


def fetch_permitted(url):
    """Read a page for discovery only where the publisher's robots.txt permits it."""
    if stored := recent_pages.get(url):
        return stored
    require_permission(url)
    page = fetch_html(url)
    recent_pages.put(url, page)
    return page


def read_body(response, limit, deadline):
    chunks, size = [], 0
    while size < limit:
        if monotonic() > deadline:
            raise RequestException('The website took too long to respond.')
        chunk = response.read1(min(65536, limit - size))
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b''.join(chunks)


def fetch_document(url, *, complete_html=False):
    deadline = monotonic() + MAX_SECONDS
    try:
        for _ in range(5):
            if monotonic() > deadline:
                raise RequestException('The website took too long to respond.')
            page = urlsplit(url)
            host = page.hostname
            if page.scheme not in ('http', 'https') or not host or page.username is not None:
                raise RequestException('Use a public HTTP(S) URL without credentials.')
            port = 443 if page.scheme == 'https' else 80
            if page.port not in (None, port):
                raise RequestException('Use a standard web port.')
            host = host.encode('idna').decode()
            address = public_ip(host, port)
            connection_type = http.client.HTTPSConnection if page.scheme == 'https' else http.client.HTTPConnection
            connection = connection_type(host, port, timeout=6)
            # Resolve once and keep the original hostname for Host and TLS verification.
            connection._create_connection = lambda _, timeout, source_address: socket.create_connection(
                (address, port), timeout, source_address
            )
            try:
                path = requote_uri(urlunsplit(('', '', page.path or '/', page.query, '')))
                connection.request('GET', path, headers={'User-Agent': 'Mozilla/5.0 ListingFinder/1.0',
                                                          'Accept-Encoding': 'identity'})
                with connection.getresponse() as response:
                    if response.status in REDIRECTS and response.getheader('Location'):
                        url = urljoin(url, response.getheader('Location'))
                        continue
                    if not 200 <= response.status < 300:
                        raise PageUnavailable(f'Website returned HTTP {response.status}.', response.status)
                    if response.getheader('Content-Encoding', 'identity') != 'identity':
                        raise RequestException('Unsupported webpage encoding.')
                    if complete_html and response.headers.get_content_type() not in ('text/html', 'application/xhtml+xml'):
                        raise RequestException('The response is not HTML.')
                    data = read_body(response, MAX_BYTES + 1 if complete_html else MAX_BYTES, deadline)
                    if complete_html and (len(data) > MAX_BYTES or response.length):
                        raise RequestException('The webpage could not be fully inspected.')
                    return data, url, response.headers
            finally:
                connection.close()
    except RequestException:
        # RequestException is an OSError; keep its status and message.
        raise
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise RequestException('The website could not be read.') from error
    raise RequestException('Too many website redirects.')

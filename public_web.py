"""Fetch bounded HTTP(S) responses from public addresses only."""
import http.client
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit, urlunsplit

from requests import RequestException
from requests.utils import requote_uri

REDIRECTS = {301, 302, 303, 307, 308}
MAX_BYTES = 1_500_000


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


def fetch_document(url, *, complete_html=False):
    try:
        for _ in range(5):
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
                        raise RequestException(f'Website returned HTTP {response.status}.')
                    if response.getheader('Content-Encoding', 'identity') != 'identity':
                        raise RequestException('Unsupported webpage encoding.')
                    if complete_html and response.headers.get_content_type() not in ('text/html', 'application/xhtml+xml'):
                        raise RequestException('The response is not HTML.')
                    data = response.read(MAX_BYTES + 1 if complete_html else MAX_BYTES)
                    if complete_html and (len(data) > MAX_BYTES or response.length):
                        raise RequestException('The webpage could not be fully inspected.')
                    return data, url, response.headers
            finally:
                connection.close()
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise RequestException('The website could not be read.') from error
    raise RequestException('Too many website redirects.')

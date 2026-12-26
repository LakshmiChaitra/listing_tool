"""Classify an actual outbound link on a public listing page."""
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from requests import RequestException
import tldextract

from listingfinder.public_web import fetch_document

UNKNOWN = 'Unknown'
LINK_TYPES = {'DoFollow', 'No Follow', UNKNOWN, 'DoFollow (publisher example)', 'No Follow (publisher example)'}
RETIRED_FIELDS = {'Site quality', 'Page readiness', 'Risk indicators', 'Score date', 'Score evidence'}
NON_FOLLOW = {'nofollow', 'sponsored', 'ugc'}
PUBLISHER_DOMAIN = tldextract.TLDExtract(cache_dir=None, suffix_list_urls=(), include_psl_private_domains=True)


def link_type(value):
    return value if isinstance(value, str) and value in LINK_TYPES else UNKNOWN


def listing_fields(row):
    clean = {key: value for key, value in row.items() if key not in RETIRED_FIELDS and key != 'Link type'}
    clean['Link type'] = link_type(row.get('Link type'))
    return clean


def public_host(url):
    parsed = urlsplit(url)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username is not None
            or parsed.port not in (None, 443 if parsed.scheme == 'https' else 80)):
        raise ValueError('Enter a valid public HTTP(S) address.')
    return parsed.hostname.rstrip('.').lower().encode('idna').decode().removeprefix('www.')


def publisher(host):
    return PUBLISHER_DOMAIN(host).top_domain_under_public_suffix or host


def nofollow_directive(value):
    return ':' not in value and bool({'nofollow', 'none'} & set(value.split()))


def blocks_following(page, headers):
    for meta in page.find_all('meta', attrs={'name': re.compile(r'^(robots|googlebot)$', re.I)}):
        if any(nofollow_directive(rule) for rule in meta.get('content', '').lower().split(',')):
            return True

    for header in headers.get_all('X-Robots-Tag', []):
        scope = ''
        for item in header.lower().split(','):
            directive = item.strip()
            if ':' in directive:
                name, value = map(str.strip, directive.split(':', 1))
                if name not in ('max-snippet', 'max-image-preview', 'max-video-preview', 'unavailable_after'):
                    scope, directive = name, value
            if scope in ('', 'googlebot') and nofollow_directive(directive):
                return True
    return False


def inspect_backlink(submission_url, published_url, website):
    publisher_host = publisher(public_host(submission_url))
    if publisher(public_host(published_url)) != publisher_host:
        raise ValueError('Use a published listing URL on the same publisher’s site.')
    target = public_host(website if '://' in website else 'https://' + website)

    try:
        data, final, headers = fetch_document(published_url, complete_html=True)
        if publisher(public_host(final)) != publisher_host:
            return UNKNOWN, 'The listing page redirects to a different site.'
    except (RequestException, ValueError):
        return UNKNOWN, 'The published listing page could not be inspected.'

    # HTML keeps the first occurrence of duplicate attributes. Match browser parsing.
    page = BeautifulSoup(data, 'html.parser', from_encoding=headers.get_content_charset(),
                         on_duplicate_attribute='ignore')
    if page.find('meta', attrs={'http-equiv': re.compile(r'^refresh$', re.I)}):
        return UNKNOWN, 'The published listing page redirects.'
    base_tag = page.find('base', href=True)
    try:
        base = urljoin(final, base_tag['href']) if base_tag else final
    except ValueError:
        return UNKNOWN, 'The link destinations on this page could not be determined.'
    page_nofollow = blocks_following(page, headers)
    types = set()
    for anchor in page.find_all('a', href=True):
        if anchor.find_parent(['template', 'noscript']) or anchor.find_parent(attrs={'hidden': True}) or anchor.has_attr('hidden'):
            continue
        try:
            destination = public_host(urljoin(base, anchor['href']))
        except ValueError:
            continue
        if destination != target:
            continue
        rel = set(re.split(r'[\s,]+', ' '.join(anchor.get('rel', [])).lower()))
        types.add('No Follow' if page_nofollow or rel & NON_FOLLOW else 'DoFollow')
    if len(types) == 1:
        return types.pop(), 'Checked the link to your website on the published listing page.'
    if types:
        return UNKNOWN, 'Links to your website use conflicting attributes on this page.'
    return UNKNOWN, 'No direct link to your website was found on this page.'

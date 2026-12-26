"""Read public publisher pricing for links a user supplies."""
import json
import re
from datetime import date
from urllib.parse import urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from requests import RequestException

from listingfinder.backlinks import public_host, publisher
from listingfinder.paths import DATA
from listingfinder.public_web import fetch_document

MAX_LINKS = 8
MAX_PAGE_LINKS = 600
REVIEWED_ON = date(2026, 12, 11)
PRICE_REVIEWS = json.loads((DATA / 'pricing_reviews.json').read_text(encoding='utf-8'))
PLACEMENT = (r'(?:business |company |directory |public |basic |standard |starter |website |blog )*'
             r'(?:listings?|submissions?|publishing|uploads?|(?:business |company )profiles?|classified ads?)')
PRICE = (r'(?:(?:US\$|CA\$|A\$|\$|₹|€|£|USD|AED|QAR|SAR|INR|EUR|GBP)\s*[0-9][0-9,.]*'
         r'|[0-9][0-9,.]*\s*(?:USD|AED|QAR|SAR|INR|EUR|GBP)\b)')
FREE = re.compile(
    rf'\b(?:free\s+{PLACEMENT}\b'
    rf'|{PLACEMENT}\s+(?:is |are )?(?:100% )?(?:free\b(?!\s+(?:trial|for the first))|at no (?:cost|charge))'
    r'|(?:add|list|claim|submit|register|publish|upload)\s+(?:your |a |an |the )?'
    r'(?:business|company|website|site|blog|article|press release|pdf|image|photos?|listing|ad)'
    r'(?:\s+(?:listing|profile))?\s+(?:for free|free of charge|at no (?:cost|charge))'
    r'|no\s+(?:business listing|listing|submission|posting|upload) fees?)\b'
    r'|(?:basic|starter|standard)\s+(?:plan )?(?:is )?free if you (?:add|submit|publish) (?:it|(?:your|the) (?:business|listing|article))'
    r'|(?:أضف|اضف|إضافة|أدرج|سجل|إدراج)\s+(?:شركتك|شركة|نشاطك|عملك)\s*(?:مجانا|مجانًا|مجاناً|بدون رسوم)', re.I
)
REQUIRED = re.compile(
    rf"\b(?:only paid\s+{PLACEMENT}|{PLACEMENT}\s+(?:are |is )?(?:paid only|not free)"
    rf"|no free\s+{PLACEMENT}|(?:payment|paid (?:plan|membership))\s+(?:is )?required\s+"
    r"(?:to (?:list|submit|post|publish|upload)|for (?:listings?|submissions?|publishing|uploads?))"
    rf"|is {PLACEMENT} free[^?]{{0,70}}\?\s*(?:pricing\s+)?it (?:isn't|is not) free)\b", re.I
)
PAID_OFFER = re.compile(
    rf'\b(?:{PLACEMENT}\b\s*(?:fee|price|costs?|starts? (?:at|from)|fees? (?:is|are)|from)?'
    rf'\s*[:–—-]?\s*{PRICE}|paid (?:listing )?plans? starts? (?:at|from)\s*{PRICE}'
    rf'|pay (?:a )?(?:one-time |annual |monthly )?{PRICE}\s*(?:fee )?for (?:an? |the )?'
    rf'(?:verified |premium )?{PLACEMENT})', re.I
)
PRICING_LINK = re.compile(
    r'^(?:(?:business |listing |submission )?(?:pricing|plans|packages|fees)|plans (?:and|&) pricing|view (?:pricing|plans))$', re.I
)
OPTIONAL_PLAN = re.compile(r'\b(?:featured|premium|promoted|sponsored|upgrade|advertising)\b', re.I)
INACTIVE_FREE = re.compile(
    r'\b(?:free trial|for the first \d+|for \d+ (?:days?|months?)|formerly free'
    r'|free(?: [\w-]+){1,6} (?:ended|was discontinued|is no longer available))\b', re.I
)


def normalize_url(value):
    url = value.strip()
    if '://' not in url:
        url = 'https://' + url
    parsed = urlsplit(url)
    host = public_host(url)
    if '.' not in host:
        raise ValueError('Enter a public website address.')
    return urlunsplit(parsed._replace(fragment=''))


def context(match, text):
    start = max(0, match.start() - 45)
    end = min(len(text), match.end() + 85)
    return ('…' if start else '') + text[start:end] + ('…' if end < len(text) else '')


def positive_price(match):
    return bool(re.search(r'[1-9]', re.search(PRICE, match.group(), re.I).group()))


def read_page(url):
    payload, final, headers = fetch_document(url, complete_html=True)
    page = BeautifulSoup(payload, 'html.parser', from_encoding=headers.get_content_charset())
    section = page.find('main') or page.body or page
    for tag in section.select('script, style, template, noscript, [hidden]'):
        tag.decompose()
    return section, final


TEXT_LINK = re.compile(r'https?://[^\s<>"\u201c\u201d]+', re.I)


def discover_links(value, heading=''):
    url = normalize_url(value)
    section, final = read_page(url)
    root = publisher(public_host(final))
    links = {}
    tables = []
    for table in section.find_all('table'):
        title = table.find_previous(re.compile(r'^h[1-6]$'))
        if heading and (not title or heading.casefold() not in title.get_text(' ', strip=True).casefold()):
            continue
        tables.extend(table.select('td'))
    cells = []
    for cell in tables:
        cells.extend(a['href'] for a in cell.find_all('a', href=True) if not a.has_attr('download'))
        cells.extend(match.group().rstrip('.,);]') for match in TEXT_LINK.finditer(cell.get_text(' ', strip=True)))
    candidates = cells
    if not cells and not heading:
        candidates = [a['href'] for a in section.find_all('a', href=True)
                      if not a.find_parent(['nav', 'footer', 'aside']) and not a.has_attr('download')]
    for raw in candidates:
        try:
            link = normalize_url(urljoin(final, raw))
            if publisher(public_host(link)) == root:
                continue
        except ValueError:
            continue
        links.setdefault(link, None)
    return {'links': list(links)[:MAX_PAGE_LINKS], 'total': len(links)}


def price_evidence(contents, source):
    """Collect free, required-payment and optional-upgrade statements from publisher text."""
    required = REQUIRED.search(contents)
    free = next((match for match in FREE.finditer(contents)
                 if not re.search(r'\b(?:no|not|never|formerly|discontinued)\s+(?:an?\s+)?$', contents[max(0, match.start()-28):match.start()], re.I)
                 and not re.match(r'\s*(?:\?|,? or how)', contents[match.end():], re.I)
                 and not INACTIVE_FREE.search(contents[match.start():match.end()+92].split('. ')[0])
                 and not (required and required.start() <= match.start() < required.end())), None)
    offers = [match for match in PAID_OFFER.finditer(contents)
              if not re.search(r'\b(?:no|waived|discount off|save)\s*$', contents[max(0, match.start()-24):match.start()], re.I)]
    # A zero-priced listing is free only when the page states the price for the listing itself.
    zero = next((match for match in offers if not positive_price(match)
                 and re.match(PLACEMENT, match.group(), re.I)
                 and not INACTIVE_FREE.search(contents[match.start():match.end()+40])), None)
    free = free or zero
    offers = [match for match in offers if positive_price(match)]
    price = next((match for match in offers if not OPTIONAL_PLAN.search(
        contents[max(0, match.start()-12):match.end()])), None)
    upgrade = next(iter(offers), None)
    evidence = {kind: {'quote': context(match, contents), 'source': source}
                for kind, match in (('free', free), ('required', required), ('price', price), ('upgrade', upgrade)) if match}
    return evidence


def inspect_page(url):
    section, final = read_page(url)
    return price_evidence(' '.join(section.stripped_strings), final), section, final


def antops_free_options():
    business_first = ('tripadvisor.com', 'trustpilot.com', 'gravatar.com', 'seller.ae')
    eligible = {host: review for host, review in PRICE_REVIEWS.items()
                if review[0] in ('Free', 'Free + paid')}
    ordered = [host for host in business_first if host in eligible]
    ordered.extend(sorted(eligible.keys() - set(business_first)))
    return {'checked': REVIEWED_ON.isoformat(), 'options': [
        {'name': host, 'url': f'https://{host}/', 'status': eligible[host][0],
         'source': eligible[host][1], 'summary': eligible[host][2]}
        for host in ordered
    ]}


def reviewed_price(row):
    url = row['url']
    parsed = urlsplit(url)
    if parsed.path not in ('', '/') or parsed.query or not 0 <= (date.today() - REVIEWED_ON).days <= 90:
        return row
    saved = PRICE_REVIEWS.get(public_host(url))
    if saved is None:
        return row
    status, source, summary = saved
    return dict(row, status=status, evidence=[{'source': source, 'quote': summary}],
                message=f'Publisher terms verified {REVIEWED_ON.isoformat()}.')


def check_price(value):
    row = {'input': value, 'status': 'Unknown', 'evidence': []}
    try:
        url = normalize_url(value)
    except ValueError:
        return dict(row, message='Enter a valid public HTTP or HTTPS URL.')
    row['url'] = url
    try:
        evidence, page, final = inspect_page(url)
        if publisher(public_host(final)) != publisher(public_host(url)):
            return reviewed_price(dict(row, message='The page redirected to a different website.'))
    except (RequestException, ValueError):
        return reviewed_price(dict(row, message='The page is inaccessible or its pricing could not be read.'))

    if not (evidence.get('required') or (evidence.get('free') and evidence.get('upgrade'))):
        for link in page.find_all('a', href=True):
            if not PRICING_LINK.fullmatch(link.get_text(' ', strip=True)):
                continue
            try:
                pricing_url = normalize_url(urljoin(final, link['href']))
                if pricing_url in (url, final) or publisher(public_host(pricing_url)) != publisher(public_host(final)):
                    continue
            except ValueError:
                continue
            try:
                extra, _, pricing_final = inspect_page(pricing_url)
                if publisher(public_host(pricing_final)) == publisher(public_host(final)):
                    evidence = extra | evidence
            except (RequestException, ValueError):
                pass
            break

    if evidence.get('required') and evidence.get('free'):
        return dict(row, message='The publisher shows conflicting free and required-payment terms.',
                    evidence=[evidence['free'], evidence['required']])
    if evidence.get('free'):
        details = [evidence['free']]
        if evidence.get('upgrade'):
            details.append(evidence['upgrade'])
            return dict(row, status='Free + paid', evidence=details)
        return dict(row, status='Free', evidence=details)
    if paid := evidence.get('required') or evidence.get('price'):
        return dict(row, status='Paid', evidence=[paid],
                    message='' if 'required' in evidence else 'A paid option is published. A free option could not be confirmed.')
    return reviewed_price(dict(row, message='No clear price or free submission terms were found.'))

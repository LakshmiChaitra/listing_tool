"""Read a business website and suggest search details. Suggestions are guesses for the user to review."""
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from requests import RequestException

from listingfinder.brief import STOP, TERMS
from listingfinder.engine import CATS, COUNTRY_DOMAINS, NAMED_COUNTRY, COUNTRY_ALIASES, domain
from listingfinder.page_facts import Page, clean
from listingfinder.public_web import fetch_permitted

SECTIONS = {
    'about': r'about|company|who-we-are|our-story', 'services': r'services?|solutions|what-we-do', 'products': r'products?|shop|catalog|collections?|store',
    'contact': r'contact|locations?|find-us'}
GENERIC_WORDS = STOP | set('home about contact blog news login cart menu search privacy policy terms shop more read view all new get learn '
                           'request quote free shipping sale faq support careers team gallery why how what this that you are can will have has '
                           'not but was its use one out any other which their been more than into over who when'.split())


def business_data(soup):
    """Collect the organisation facts a site publishes about itself."""
    facts = {'names': [], 'places': [], 'offers': []}

    def read(node, depth=0):
        if depth > 6 or not isinstance(node, (dict, list)):
            return
        if isinstance(node, list):
            for item in node[:60]:
                read(item, depth + 1)
            return
        kind = ' '.join(map(str, node['@type'])) if isinstance(node.get('@type'), list) else str(node.get('@type', ''))
        name = node.get('name')
        if isinstance(name, str):
            if re.search(r'Organization|Business|Store|Corporation|WebSite|Restaurant|Agency', kind):
                facts['names'].append(clean(name, 80))
            elif re.search(r'Product|Service|Offer|Course', kind):
                facts['offers'].append(clean(name, 60))
        address = node.get('address')
        if isinstance(address, dict):
            country = address.get('addressCountry')
            country = country.get('name') if isinstance(country, dict) else country
            facts['places'].append([clean(value, 60) for value in (address.get('addressLocality'), address.get('addressRegion'), country) if isinstance(value, str)])
        for value in node.values():
            read(value, depth + 1)
    for tag in soup.find_all('script', type='application/ld+json')[:10]:
        try:
            read(json.loads(tag.string or ''))
        except (ValueError, RecursionError):
            continue
    return facts


def load(url):
    data, final = fetch_permitted(url)
    soup = BeautifulSoup(data, 'html.parser')
    facts = business_data(soup)
    return Page(soup, final), facts


def sitemap_pages(home):
    try:
        data, _ = fetch_permitted(urljoin(home, '/sitemap.xml'))
    except RequestException:
        return []
    found = re.findall(r'<loc>\s*(https?://[^\s<]+)', data.decode('utf-8', 'replace'))[:500]
    return [link for link in found if domain(link) == domain(home) and not link.endswith('.xml')]


def label_phrases(pages):
    """Read short headings and menu entries that name products or services."""
    counts = Counter()
    for kind, page in pages:
        tags = page.soup.select('h2, h3' if kind in ('services', 'products') else 'nav a, h2')
        for tag in tags[:80]:
            label = clean(tag.get_text(' ', strip=True), 60)
            found = re.findall(r"[a-z][a-z&'-]+", label.casefold())
            if 1 <= len(found) <= 5 and not set(found) <= GENERIC_WORDS and not set(found) & {'cart', 'login', 'policy', 'blog', 'contact', 'about', 'home', 'copyright'}:
                counts[label] += 3 if kind in ('services', 'products') else 1
    return [label for label, _ in counts.most_common(12)]


def keywords(text):
    found = [word for word in re.findall(r"[a-z][a-z-]{2,}", text.casefold())]
    pairs = Counter(f'{first} {second}' for first, second in zip(found, found[1:])
                    if first not in GENERIC_WORDS and second not in GENERIC_WORDS and first != second)
    return [phrase for phrase, count in pairs.most_common(8) if count >= 2]


def analyze(url):
    """Return suggested business details with the page each one came from."""
    home, facts = load(url)
    links = {}
    addresses = [target for target, _ in home.links() if domain(target) == domain(home.url)]
    mapped = [] if len(addresses) > 5 else sitemap_pages(home.url)
    for target in (*addresses, *mapped):
        path = urlsplit(target).path.strip('/')
        for kind, words in SECTIONS.items():
            if kind not in links and path and path.count('/') <= 1 and re.search(rf'(?:^|[/_-])(?:{words})(?:[/._-]|$)', path, re.I):
                links[kind] = target
    pages, read = [('home', home)], {home.url: 'Homepage'}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for kind, future in [(kind, pool.submit(load, target)) for kind, target in links.items()]:
            try:
                page, more = future.result()
            except (RequestException, ValueError):
                continue
            if domain(page.url) == domain(home.url) and page.url not in read:
                pages.append((kind, page))
                read[page.url] = kind.capitalize() + ' page'
                for name, values in more.items():
                    facts[name].extend(values)
    # Titles and descriptions say more about the business than the full page text.
    summary = ' '.join(f'{page.title} {page.h1} {page.description}' for _, page in pages)
    text = ' '.join(page.text for _, page in pages)
    scores = {name: sum(8 * len(re.findall(rf'\b{re.escape(word)}s?\b', summary, re.I)) + min(12, len(re.findall(rf'\b{re.escape(word)}s?\b', text, re.I)))
                        for word in words) for name, words in CATS.items()}
    ranked = sorted((name for name in scores if scores[name] >= 8), key=lambda name: -scores[name])
    industries = [name for name in ranked[:2] if scores[name] >= 0.6 * scores[ranked[0]]]
    names = [*facts['names'], home.site_name, re.split(r'\s[|–—-]\s', home.title)[0]]
    stem = domain(home.url).split('.')[0]
    name = next((name for name in names if name and re.sub(r'\W', '', name.casefold())[:5] in stem.replace('-', '')), next(filter(None, names), ''))
    countries = Counter(COUNTRY_ALIASES.get(found, found) for found in NAMED_COUNTRY.findall(summary + ' ' + ' '.join(page.text for kind, page in pages if kind == 'contact')))
    suffix = next((country for country, end in COUNTRY_DOMAINS.items() if home.host.endswith('.' + end)), '')
    offers = list(dict.fromkeys([*facts['offers'], *label_phrases(pages)]))[:12]
    related = [stem for stem in TERMS['related'] if re.search(r'\b' + stem, summary, re.I)]
    wholesale = len(re.findall(r'\b(?:b2b|wholesale|manufactur\w+|suppliers?|distributors?|oem|enterprise)\b', summary, re.I))
    consumer = len(re.findall(r'\b(?:shop|buy now|add to cart|book|patients?|families|students?|customers?)\b', summary, re.I))
    return {'website': home.url, 'business_name': clean(name, 80), 'industries': industries, 'products': offers, 'keywords': keywords(summary + ' ' + text[:6000]),
            'sub_industry': TERMS['related'][related[0]][0] if related else '',
            'countries': list(dict.fromkeys(filter(None, [suffix, *(country for country, _ in countries.most_common(3))]))),
            'places': [', '.join(place) for place in facts['places'] if place][:3], 'audience': 'B2B' if wholesale > consumer else 'B2C' if consumer else '',
            'description': home.description or home.h1, 'sources': [{'url': address, 'label': label} for address, label in read.items()]}

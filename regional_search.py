"""Translate directory search filters into provider locales and search terms."""
import re
from urllib.parse import urljoin, urlsplit

from requests import RequestException

from backlinks import public_host, publisher
from existing_import import websites_in_text
from pricing import normalize_url, read_page

LOCALES = {
    'Argentina': 'ar-es', 'Australia': 'au-en', 'Austria': 'at-de', 'Bahrain': 'bh-ar',
    'Bangladesh': 'bd-en', 'Belgium': 'be-en', 'Brazil': 'br-pt', 'Canada': 'ca-en',
    'Chile': 'cl-es', 'China': 'cn-zh', 'Colombia': 'co-es', 'Czechia': 'cz-cs',
    'Denmark': 'dk-da', 'Egypt': 'eg-ar', 'Finland': 'fi-fi', 'France': 'fr-fr',
    'Germany': 'de-de', 'Greece': 'gr-el', 'Hong Kong': 'hk-en', 'Hungary': 'hu-hu',
    'India': 'in-en', 'Indonesia': 'id-id', 'Ireland': 'ie-en', 'Israel': 'il-he',
    'Italy': 'it-it', 'Japan': 'jp-jp', 'Kenya': 'ke-en', 'Kuwait': 'kw-ar', 'Malaysia': 'my-en',
    'Mexico': 'mx-es', 'Netherlands': 'nl-nl', 'New Zealand': 'nz-en', 'Nigeria': 'ng-en',
    'Norway': 'no-no', 'Oman': 'om-ar', 'Pakistan': 'pk-en', 'Peru': 'pe-es',
    'Philippines': 'ph-en', 'Poland': 'pl-pl', 'Portugal': 'pt-pt', 'Qatar': 'qa-ar',
    'Romania': 'ro-ro', 'Saudi Arabia': 'sa-ar', 'Singapore': 'sg-en', 'South Africa': 'za-en',
    'South Korea': 'kr-kr', 'Spain': 'es-es', 'Sweden': 'se-sv', 'Switzerland': 'ch-de',
    'Taiwan': 'tw-tzh', 'Thailand': 'th-th', 'Turkey': 'tr-tr', 'Türkiye': 'tr-tr',
    'USA': 'us-en', 'Ukraine': 'ua-uk', 'United Arab Emirates': 'ae-ar',
    'United Kingdom': 'uk-en', 'Vietnam': 'vn-vi',
}
ARABIC = re.compile(r'[\u0600-\u06ff]')
HINDI = re.compile(r'[\u0900-\u097f]')
DIRECTORY_SIGNAL = re.compile(
    r'\b(?:business|company|companies|trade|commercial|supplier|startup|local) '
    r'(?:directory|directories|listing|listings|database|profiles?)\b'
    r'|\b(?:directory listings?|yellow pages|local citations?|free basic listing)\b'
    r'|\b(?:add|list|claim|submit|register) (?:a |your |the )?(?:business|company|supplier|startup|listing)\b'
    r'|branchenbuch|annuaire professionnel|bedrijvengids|guia comercial|directorio empresarial'
    r'|دليل (?:الشركات|الأعمال|التجاري)|أضف شركتك|व्यापार निर्देशिका|बिजनेस लिस्टिंग', re.I,
)
ROUNDUP_PATH = re.compile(r'listing-sites|citation-sites|business-director(?:ies|y-sites)|directory-sites|citation-checklist', re.I)
ROUNDUP_SOURCES = {
    'Qatar': ('https://www.4seohelp.com/qatar-business-listing-sites-list/',),
    'United Arab Emirates': ('https://oshimtara.com/uae-business-citation-checklist/',),
    'India': ('https://www.4seohelp.com/india-business-listing-sites-list/',),
    'USA': ('https://www.brightlocal.com/resources/top-citation-sites/location/usa-free/',),
}
NON_DIRECTORY_HOSTS = {'google', 'bing', 'apple', 'facebook', 'instagram', 'youtube', 'linkedin', 'x', 'twitter', 'reddit'}
MAX_LINKS_PER_ROUNDUP = 36


def directory_roundups(regions, candidates):
    rounds = {}
    for region in regions:
        country = region.rsplit(', ', 1)[-1]
        sources = list(ROUNDUP_SOURCES.get(country, ()))
        for url, market, _, _ in candidates:
            if market == region and ROUNDUP_PATH.search(urlsplit(url).path) and url not in sources:
                sources.append(url)
                if len(sources) == 2:
                    break
        for source in sources:
            rounds.setdefault(source, []).append(region)
    return rounds


def roundup_links(url, excluded):
    try:
        page, final = read_page(url)
    except (RequestException, ValueError):
        return []
    source_domain = publisher(public_host(final))
    tables = page.select('table td')
    links = []
    if tables:
        for cell in tables:
            links.extend(a['href'] for a in cell.select('a[href]:not([download])'))
            links.extend(address.geturl() for _, address in websites_in_text(cell.get_text(' ', strip=True)))
    else:
        links.extend(a['href'] for a in page.select('a[href]:not([download])')
                     if not a.find_parent(['nav', 'footer', 'aside', 'header']))
    by_site = {}
    for value in links:
        try:
            link = normalize_url(urljoin(final, value))
            site = publisher(public_host(link))
        except (ValueError, UnicodeError):
            continue
        if site == source_domain or site in excluded or site.split('.', 1)[0] in NON_DIRECTORY_HOSTS:
            continue
        # Prefer a publisher's explicit submission path to its directory homepage.
        path = urlsplit(link).path
        rank = 2 if re.search(r'add|submit|claim|register|get-listed|free-listing', path, re.I) else int(path in ('', '/'))
        if site not in by_site or rank > by_site[site][0]:
            by_site[site] = rank, link
    ordered = sorted(by_site.values(), key=lambda item: -item[0])
    return [link for _, link in ordered[:MAX_LINKS_PER_ROUNDUP]]


def provider_locale(region, query):
    country = region.rsplit(', ', 1)[-1]
    locale = LOCALES.get(country, 'wt-wt')
    if locale.endswith('-ar') and not ARABIC.search(query):
        return locale[:2] + '-en'
    if country == 'India' and HINDI.search(query):
        return 'in-hi'
    return locale


def directory_search_hit(hit):
    context = ' '.join(str(hit.get(key) or '') for key in ('title', 'body', 'href'))
    return bool(DIRECTORY_SIGNAL.search(re.sub(r'[-_/.]+', ' ', context)))


def local_directory_queries(region, market):
    country = region.rsplit(', ', 1)[-1]
    if country == 'India':
        return ['भारत व्यापार निर्देशिका मुफ्त कंपनी लिस्टिंग',
                'site:.in add business free directory company registration',
                'India free business database SME supplier company online register']
    if country == 'Qatar':
        return ['دليل الشركات قطر أضف شركتك',
                'site:.qa أضف شركتك دليل الشركات',
                'Doha "business directory" "add listing"']
    if country == 'United Arab Emirates':
        return [f'site:.ae {market} add your business free listing',
                f'{market} local directory list or claim company profile']
    local_terms = {
        'Germany': 'Branchenbuch Firma kostenlos eintragen',
        'France': 'annuaire professionnel ajouter entreprise gratuitement',
        'Netherlands': 'bedrijvengids gratis bedrijf aanmelden',
        'Brazil': 'guia comercial cadastrar empresa grátis',
        'Mexico': 'directorio empresarial registrar negocio gratis',
        'Saudi Arabia': 'دليل الشركات السعودية أضف شركتك مجانا',
    }
    return [f'{market} {local_terms[country]}'] if country in local_terms else []

from upgrade import FREE_BUSINESS
import json, re
from datetime import date
from pathlib import Path
from urllib.parse import unquote, urlsplit, urljoin
import tldextract
from bs4 import BeautifulSoup
from requests import RequestException
from pricing import INACTIVE_FREE, FREE, PRICING_LINK, price_evidence
from public_web import fetch_html, fetch_permitted
BASE=Path(__file__).parent
extract=tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
def domain(u):
    x=extract(u); return x.top_domain_under_public_suffix or x.domain

def fetch(u):
    data, final = fetch_html(u)
    return BeautifulSoup(data, 'html.parser'), final

def fetch_listing(u):
    data, final = fetch_permitted(u)
    return BeautifulSoup(data, 'html.parser'), final

def text(s):
    for tag in s(['script','style','noscript']): tag.decompose()
    return ' '.join(s.stripped_strings)
CATS={'Education':['education','learning','grammar','language','student','teacher','course','school'], 'Technology':['software','saas','developer','technology','artificial intelligence','api'], 'Healthcare':['health','medical','clinic','patient','therapy'], 'Finance':['finance','accounting','investment','insurance'], 'Real Estate':['property','real estate','housing'], 'Travel':['travel','hotel','tourism'], 'Marketing':['marketing','advertising','seo'], 'Manufacturing':['manufacturing','industrial','supplier'], 'Legal':['legal','lawyer','attorney'], 'Retail':['shop','store','products','shopping','retail','clothing','apparel','fashion','boutique','thrift']}

SUBMISSION_TYPES = json.loads((BASE / 'submission_types.json').read_text(encoding='utf-8'))
BUSINESS_LISTING = 'Business Listing'
LOCAL_SUBMISSION_TYPES = {BUSINESS_LISTING, 'Classified Submission'}
GLOBAL_SUBMISSION_TYPES = set(SUBMISSION_TYPES) - LOCAL_SUBMISSION_TYPES
MAP_PROVIDERS = {'google', 'bing'}


CITIES = json.loads((BASE / 'cities.json').read_text(encoding='utf-8'))
UAE = 'United Arab Emirates'
US_CITY_REGIONS = {f'{city}, {state}, USA' for state, cities in CITIES['USA'].items() for city in cities}
UAE_CITY_REGIONS = {f'{city}, {UAE}' for city in CITIES[UAE]}
CITY_REGIONS = US_CITY_REGIONS | UAE_CITY_REGIONS


OPTIONAL_COST = re.compile(r'\bpaid (?:upgrades?|plans?|features?|additions?|promotions?|options?|extras?)|\bpremium\b|\boptional paid', re.I)


def reviewed_rows(category, regions, excluded, submission_type, *, paid=False):
    rows = []
    for record in json.loads((BASE / 'reviewed_listings.json').read_text(encoding='utf-8')):
        price = record.get('paid_price')
        if paid != (price is not None):
            continue
        if paid and not (price['currency'] == 'USD' and 0 < price['cents'] < 500):
            continue
        if record['type'] != submission_type:
            continue
        region = record.get('region', 'Global')
        markets = {region, *record.get('additional_regions', [])}
        if record.get('state_sections'):
            markets.update(selected for selected in regions if selected.endswith(', USA') and selected not in CITY_REGIONS)
        match = next((selected for selected in regions if selected in markets), None)
        country_coverage = None
        if not match and not paid and (countries := record.get('countrywide_regions')):
            match = next((selected for selected in regions if ', ' in selected
                          and selected.rsplit(', ', 1)[-1] in countries), None)
            if match:
                country_coverage = match.rsplit(', ', 1)[-1]
        if match:
            region = match
        elif not (region == 'Global' and submission_type in GLOBAL_SUBMISSION_TYPES):
            continue
        key = domain(record['url'])
        age = (date.today() - date.fromisoformat(record['checked'])).days
        if key in excluded or not 0 <= age <= (30 if paid else 90) or not (
            record.get('all_industries') or category in record['industries']
        ):
            continue
        row = {
            'Website': key, 'Submission URL': record['submit'], 'Category': category or 'General Business',
            'Search region': region, 'Submission Type': record['type'],
            'Evidence URL': record['source'],
            'Status': 'Publisher review; live availability and eligibility pending',
            'DA': None, 'PA': None, 'Spam score': None,
            'Verification': 'Publisher review', 'Checked on': record['checked'],
            'Locations served': [selected for selected in regions if selected in markets] or [region],
            'Pricing status': PRICE_PAID if paid else FREE_UPGRADES if OPTIONAL_COST.search(
                record['evidence'] + ' ' + record['requirements']) else FREE_ONLY,
            'Match reason': 'Reviewed publisher record',
        }
        evidence = f"Publisher review ({record['checked']}): {record['evidence']} {record['requirements']}"
        if country_coverage:
            evidence += f' Accepts businesses in the selected area through its {country_coverage} directory.'
        if paid:
            row.update({'Price (USD)': price['cents'] / 100, 'Billing': price['billing'],
                        'Price evidence': evidence})
        else:
            row['Free evidence'] = evidence
        rows.append(row)
    return rows
PAID = re.compile(
    r'(?:listing|submission|membership) (?:fee|cost) (?:of |is )?(?:\$|QAR|AED)\s*(?:[1-9]\d*|0\.\d*[1-9])'
    r'|paid listings only|paid membership required|subscription required', re.I
)
NO_FREE_LISTING = re.compile(
    r'\b(?:no free (?:business |basic )?listings?|listings? (?:are|is) (?:not free|paid only)'
    r'|only paid (?:business )?listings?|(?:payment|paid plan) required (?:to list|to publish)'
    r'|(?:لا يوجد|لا يتوفر|لا نوفر)\s+(?:أي\s+)?(?:إدراج|إضافة|تسجيل)\s+مجاني)\b', re.I
)
# Wording used by directories in the languages the search terms cover.
LOCAL_ACTION = (r'(?:firma|unternehmen|betrieb) (?:kostenlos |gratis )?(?:eintragen|anmelden|hinzufügen)'
                r'|(?:ajouter|inscrire|référencer) (?:votre|mon|une) (?:entreprise|société)'
                r'|(?:registrar?|añadir|agregar|publicar?) (?:tu|su|mi|una) (?:empresa|negocio)'
                r'|(?:cadastr(?:ar|e)|adicion(?:ar|e)|registar) (?:a |sua |a sua )?(?:empresa|negócio)'
                r'|(?:bedrijf|onderneming) (?:gratis )?(?:aanmelden|toevoegen)'
                r'|(?:aggiungi|registra|inserisci) (?:la tua |la )?(?:azienda|attività)')
LOCAL_FREE = (r'(?:firma|unternehmen|betrieb) (?:kostenlos|gratis) (?:eintragen|anmelden)|kostenloser? (?:firmen)?eintrag'
              r'|inscription gratuite|(?:ajouter|inscrire|référencer) (?:votre|mon) (?:entreprise|société) gratuitement'
              r'|(?:registrar?|añadir|agregar|publicar?) (?:tu|su) (?:empresa|negocio) gratis'
              r'|(?:cadastr(?:ar|e)) (?:a |sua )?empresa (?:grátis|gratuitamente)|cadastro gratuito'
              r'|(?:bedrijf|onderneming) gratis (?:aanmelden|toevoegen)|gratis (?:bedrijfs)?vermelding'
              r'|(?:aggiungi|registra|inserisci) (?:la tua )?(?:azienda|attività) gratis')
BUSINESS_ACTION = re.compile(
    r'\b(?:(?:add|list|claim|register|submit|create) (?:your |a |an |my |new |this |the )?'
    r'(?:business|company|supplier|practice|firm|shop|store|agency|brand|organi[sz]ation)(?: (?:profile|listing))?'
    r'|sign ?up for (?:a |your )?free (?:business )?listing|claim (?:your |a |my )?(?:free )?(?:business )?profile'
    r'|(?:add|claim|create|submit|post) (?:your |a |an |new |my )?(?:free |business |company )*listing|free (?:business )?listing'
    r'|(?:apply for|join) (?:a |our |the )?(?:free |basic |business |supplier )*(?:listing|directory|supplier list)'
    r'|(?:add|post) (?:a )?new business|get (?:your (?:business|company) )?listed|list (?:yourself|for free)'
    r'|(?:أضف|إضافة|اضف|أدرج|سجل|سجّل|تسجيل)\s+(?:شركتك|شركة|نشاطك|نشاط|عملك|مؤسستك)'
    + '|' + LOCAL_ACTION + r')\b', re.I
)
FREE_PROFILE = re.compile(
    r'\b(?:list (?:your (?:business|company|practice|firm|shop|store) )?(?:for )?free\b(?! (?:trial|account|quote))'
    r'|(?:add|list|claim|register|submit) your (?:business|company|practice|firm|listing)\b[^.!?]{0,40}[.!?]? ?(?:it.s|this is|100%) (?:completely |totally )?free'
    r'|(?:business|company).s free (?:\w+ )?business profile|free (?:basic |standard )?(?:(?:business|company|supplier|directory) )?(?:listing|profile)s?'
    r'|(?:add|list|claim|register) (?:your |a |the )?(?:business|company|supplier|listing|profile)'
    r'(?: listing| profile)? (?:for free|at no (?:cost|charge))'
    r'|(?:listing|profile) (?:is |are )?(?:free|at no (?:cost|charge))'
    r'|(?:إدراج|إضافة|تسجيل|أضف|اضف|أدرج|سجل|سجّل)\s+(?:شركتك|شركة|نشاطك|نشاط|عملك|مؤسستك)?'
    r'\s*(?:مجان[ً]?ا[ً]?|مجاني[ة]?|بدون رسوم)'
    + '|' + LOCAL_FREE + r')\b', re.I
)
BUSINESS_FIELD = re.compile(
    r'\b(?:(?:business|company|supplier|organi[sz]ation|firm|store|shop|brand)\s*(?:name|details|website|address|category)|listing (?:title|name)'
    r'|(?:اسم|عنوان|موقع)\s+(?:الشركة|النشاط|المؤسسة)'
    r'|firmenname|nom de l.entreprise|nombre de (?:la empresa|tu negocio)|nome da empresa|bedrijfsnaam|nome azienda)\b', re.I
)
ACTION_PATH = re.compile(
    r'(?:^|/)(?:add|claim|submit|list|register|signup|sign-up|create|apply|join|get-listed|free-listing|post-new-business)'
    r'(?:[/._-]|$)|(?:business|company|supplier)[_-]?(?:registration|listing|submission|signup|sign-up)'
    r'|(?:add|submit|free|new|post)-?(?:listing|business|company)|list-?your-?business|(?:^|/)listings?/(?:new|add|create)'
    r'|eintragen|inscription|registrar|cadastr|aanmelden', re.I
)
LOGIN_PATH = re.compile(r'(?:^|/)(?:login|log-in|signin|sign-in|my-account|account|users?|auth|post)(?:[/._-]|$)', re.I)
INFO_PATH = re.compile(r'(?:^|/)(?:blog|news|articles?|help|support|guides?|reviews?|about|faq)(?:[/._-]|$)', re.I)
REGIONAL_MARKETS = {
    'USA': r'united states|usa|u\.s\.(?:a\.)?', 'United Kingdom': r'united kingdom|great britain|uk',
    'United Arab Emirates': r'united arab emirates|uae|dubai|abu dhabi|sharjah|ajman|fujairah|ras al khaimah|umm al quwain|الإمارات|الامارات|دبي|أبوظبي|أبو ظبي|الشارقة',
    'India': r'india|indian|bharat|भारत|मुंबई|दिल्ली|bengaluru|bangalore|mumbai|new delhi|hyderabad|chennai|pune|kolkata|ahmedabad|jaipur|surat|lucknow|kerala|gujarat|maharashtra',
    'Qatar': r'qatar|doha|قطر|الدوحة|دوحة',
    'Global': r'worldwide|across the world|global (?:business|supplier|company) directory|international (?:business|supplier|company) directory|businesses from around the world|across multiple countries',
}


# Only titles, headings and routes can establish the focus of a city-specific page.
# Use the state as additional evidence for US city names shared by multiple markets.
US_STATE_CODES = dict(zip(sorted(CITIES['USA']), (
    'AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO '
    'MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY'
).split(), strict=True))
US_CITY_ALIASES = {
    'New York City': ('New York City', 'NYC'),
    'Washington': ('Washington, DC', 'Washington DC', 'District of Columbia'),
}
US_CITY_COUNTS = {
    city: sum(city in places for places in CITIES['USA'].values())
    for places in CITIES['USA'].values()
    for city in places
}


def mentions_any(phrases, context):
    pattern = '|'.join(re.escape(phrase) for phrase in phrases)
    return bool(re.search(r'(?<!\w)(?:' + pattern + r')(?!\w)', context, re.I))


def matches_market(region, page, url, context):
    if region in CITY_REGIONS or region.endswith(', USA'):
        parsed = urlsplit(url)
        headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
        route = re.sub(r'[-_/]+', ' ', unquote((parsed.hostname or '') + parsed.path))
        focus = f'{headings} {route}'
        if region in US_CITY_REGIONS:
            city, state, _ = region.split(', ')
            if not mentions_any(US_CITY_ALIASES.get(city, (city,)), focus):
                return False
            if US_CITY_COUNTS[city] > 1:
                code = US_STATE_CODES[state]
                return mentions_any((state,), f'{focus} {context}') or bool(
                    re.search(rf'{re.escape(city)}[, ]+{code}\b', f'{focus} {context}', re.I)
                )
            return True
        if region in UAE_CITY_REGIONS:
            city, _ = region.split(', ')
            return mentions_any((city, *CITIES[UAE][city]), focus)
        context = focus
        region = region.removesuffix(', USA')
    market = REGIONAL_MARKETS.get(region, re.escape(region))
    return bool(re.search(r'(?<!\w)(?:' + market + r')(?!\w)', context, re.I))


EXPLICIT_ACTION = re.compile(
    r'\b(?:add|list|claim|register|submit) (?:your|my|a|new)(?: free)? (?:business|company|practice|firm|shop|store|listing)\b'
    r'|\bfree (?:business )?listing\b', re.I)


def business_routes(page, url):
    for link in page.find_all('a', href=True):
        label = ' '.join((link.get_text(' ', strip=True), link.get('aria-label', ''), link.get('title', '')))
        if not BUSINESS_ACTION.search(label):
            continue
        try:
            target = urljoin(url, link['href']).split('#', 1)[0]
            parsed = urlsplit(target)
        except ValueError:
            continue
        if (target != url and parsed.scheme in ('http', 'https')
                and domain(target) == domain(url)
                and (ACTION_PATH.search(parsed.path) or LOGIN_PATH.search(parsed.path) or EXPLICIT_ACTION.search(label))
                and not INFO_PATH.search(parsed.path)):
            yield target


def has_listing_form(page):
    for form in page.find_all('form'):
        fields = form.select('input:not([type="hidden"]), textarea, select')
        labels = [form.get_text(' ', strip=True)]
        labels.extend(field.get(attr, '') for field in fields for attr in ('aria-label', 'placeholder', 'name'))
        if fields and BUSINESS_FIELD.search(re.sub(r'[_-]+', ' ', ' '.join(labels))):
            return True
    return False


def has_account_form(page):
    for form in page.find_all('form'):
        if form.select_one('input[type="password"]'):
            return True
        if form.select_one('input[type="email"]') and re.search(
            r'\b(?:create (?:an )?account|sign (?:in|up)|log ?in|register)\b',
            form.get_text(' ', strip=True), re.I,
        ):
            return True
    return False


# National directories count for a city or state when the page names the country it covers.
COUNTRY_NAMES = {'USA': r'united states|usa|u\.s\.a?\.?|america|american|nationwide',
                 UAE: r'united arab emirates|uae|emirates|الإمارات|الامارات'}
COUNTRY_DOMAINS = {'USA': 'us', UAE: 'ae', 'India': 'in', 'Qatar': 'qa', 'United Kingdom': 'uk', 'Germany': 'de',
                   'France': 'fr', 'Netherlands': 'nl', 'Italy': 'it', 'Spain': 'es', 'Portugal': 'pt', 'Brazil': 'br',
                   'Mexico': 'mx', 'Australia': 'au', 'Canada': 'ca', 'New Zealand': 'nz', 'South Africa': 'za',
                   'Singapore': 'sg', 'Malaysia': 'my', 'Pakistan': 'pk', 'Bangladesh': 'bd', 'Saudi Arabia': 'sa',
                   'Kuwait': 'kw', 'Oman': 'om', 'Bahrain': 'bh', 'Egypt': 'eg', 'Ireland': 'ie', 'Nigeria': 'ng',
                   'Kenya': 'ke', 'Switzerland': 'ch', 'Austria': 'at', 'Belgium': 'be', 'Poland': 'pl', 'Turkey': 'tr',
                   'Türkiye': 'tr', 'Hong Kong': 'hk', 'Philippines': 'ph', 'Indonesia': 'id', 'Vietnam': 'vn'}


def national_coverage(region, page, url):
    """Return the country whose directory also takes businesses in the selected city or state."""
    country = region.rsplit(', ', 1)[-1]
    if country == region or country not in COUNTRY_NAMES:
        return ''
    parsed = urlsplit(url)
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
    focus = headings + ' ' + re.sub(r'[-_/]+', ' ', unquote((parsed.hostname or '') + parsed.path))
    if country == UAE:
        elsewhere = [name for city, names in CITIES[UAE].items() if f'{city}, {UAE}' != region for name in (city, *names)]
    else:
        elsewhere = [*CITIES['USA'], *(city for cities in CITIES['USA'].values() for city in cities)]
    if mentions_any(elsewhere, focus):
        return ''
    named = re.search(r'(?<!\w)(?:' + COUNTRY_NAMES[country] + r')(?!\w)', focus, re.I)
    return country if named or (parsed.hostname or '').endswith('.' + COUNTRY_DOMAINS[country]) else ''


COUNTRY_LIST = [name for name in json.loads((BASE / 'locations.json').read_text(encoding='utf-8'))]
ANY_COUNTRY = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(name) for name in COUNTRY_LIST) + r')(?!\w)')


COUNTRY_ALIASES = {'UAE': UAE, 'United States': 'USA', 'UK': 'United Kingdom'}
NAMED_COUNTRY = re.compile(r'(?<!\w)(?:UAE|USA|United States|UK|' + ANY_COUNTRY.pattern.split('(?:', 1)[1])
HOST_COUNTRIES = {'india': 'India', 'bharat': 'India', 'pakistan': 'Pakistan', 'australia': 'Australia', 'canada': 'Canada',
                  'uae': UAE, 'qatar': 'Qatar', 'usa': 'USA'}


def single_country(page, url):
    """A directory named for one country is not a worldwide one, whatever its small print says."""
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1'))
    host = (urlsplit(url).hostname or '').removeprefix('www.')
    if re.search(r'\b(?:global|worldwide|international)\b', headings, re.I):
        return ''
    named = {COUNTRY_ALIASES.get(name, name) for name in NAMED_COUNTRY.findall(headings)}
    if named:
        return named.pop() if len(named) == 1 else ''
    label = extract(url).domain
    for name, country in HOST_COUNTRIES.items():
        if name in label:
            return country
    return next((country for country, suffix in COUNTRY_DOMAINS.items() if host.endswith('.' + suffix)), '')


def established(region, pages, context):
    """One passing mention of a country does not show that a directory accepts its businesses."""
    if any((urlsplit(url).hostname or '').endswith('.' + COUNTRY_DOMAINS.get(region, '?')) for _, url in pages):
        return True
    market = re.compile(r'(?<!\w)(?:' + REGIONAL_MARKETS.get(region, re.escape(region)) + r')(?!\w)', re.I)
    focus = ' '.join(tag.get_text(' ', strip=True) for page, _ in pages for tag in page.select('title, h1, h2'))
    return bool(market.search(focus) or market.search(' '.join(url for _, url in pages).replace('-', ' '))
                or len(market.findall(context)) >= 3 or len(set(ANY_COUNTRY.findall(context))) >= 15)


def served_locations(regions, pages, context):
    """Map each selected location the page covers to a short reason."""
    served = {}
    for region in regions:
        named = next(filter(None, (single_country(page, url) for page, url in pages)), '')
        if named and region.rsplit(', ', 1)[-1] != named:
            continue
        if any(matches_market(region, page, url, context) for page, url in pages) and (
                region == 'Global' or ', ' in region or established(region, pages, context)):
            served[region] = f'Covers {region}' if region != 'Global' else 'Accepts businesses worldwide'
        elif region == 'Global':
            # A country list this long shows the directory takes businesses from many markets.
            if (countries := len(set(ANY_COUNTRY.findall(context)))) >= 15:
                served[region] = f'Lists {countries} countries'
        elif any((urlsplit(url).hostname or '').endswith('.' + COUNTRY_DOMAINS.get(region, '?')) for _, url in pages):
            served[region] = f'Country website for {region}'
        else:
            country = next(filter(None, (national_coverage(region, page, url) for page, url in pages)), '')
            if country:
                served[region] = f'{country} directory that covers {region.split(", ")[0]}'
    return served


def industry_fit(category, context, broad):
    if category not in CATS:
        return 'Industry limits not checked'
    if broad.search(context):
        return 'Open to all industries'
    present = {name for name, words in CATS.items()
               if any(re.search(r'\b' + re.escape(word) + r's?\b', context, re.I) for word in words)}
    if category in present:
        return f'Mentions {category.lower()} businesses'
    # A directory with this many sectors on one page is a general one.
    return 'Lists businesses across many industries' if len(present) >= 6 else ''


NEGATED = re.compile(r'\b(?:no|not|never|formerly|discontinued)\s+(?:an?\s+)?$', re.I)
UPGRADE = re.compile(r'\b(?:premium|featured|sponsored|gold|platinum) (?:business )?(?:listings?|plans?|packages?|profiles?|memberships?)\b', re.I)
VERIFIED, PAID_ONLY, UNCONFIRMED, NO_ROUTE, BLOCKED, GONE, UNREACHABLE, INELIGIBLE = (
    'verified', 'paid', 'unconfirmed', 'no route', 'blocked', 'gone', 'unreachable', 'ineligible')
FREE_ONLY, FREE_UPGRADES, PRICE_PAID, PRICE_UNKNOWN = 'Free', 'Free with optional upgrades', 'Paid', 'Unknown'


# The pricing checker also accepts blogs, images and ads. A business listing needs its own claim.
FREE_PLACEMENT = re.compile(rf'(?=[^.]{{0,60}}(?:listing|business|company|profile))(?!free (?:classified|blog|image|photo))(?:{FREE.pattern})', re.I)


def free_statement(contents, *patterns):
    """Find a free-placement claim that is not negated, a question, or a time-limited trial."""
    for pattern in patterns:
        for match in pattern.finditer(contents):
            after = contents[match.end():match.end() + 60]
            if (NEGATED.search(contents[max(0, match.start() - 28):match.start()])
                    # "Ad-free listing" and "hassle-free submission" say nothing about price.
                    or re.search(r'\w-$', contents[max(0, match.start() - 2):match.start()])
                    or re.match(r'\s*(?:(?:guidelines?|templates?|checklists?|ideas)\b|sites?:)', after, re.I)
                    or re.match(r'\s*(?:\?|(?:\w+ )?trial\b)', after, re.I)
                    or INACTIVE_FREE.search(match.group() + after.split('. ')[0])):
                continue
            return match
    return None


def result(url, outcome, reason, *, row=None, pricing=PRICE_UNKNOWN, evidence=''):
    return {'url': url, 'outcome': outcome, 'reason': reason, 'row': row, 'pricing': pricing,
            'evidence': evidence or url}


def unavailable(url, error):
    status = getattr(error, 'status', None)
    if status in (404, 410):
        return result(url, GONE, f'The page is no longer there (HTTP {status}).')
    if status == 'robots' or status in (401, 403, 429, 451):
        return result(url, BLOCKED, str(error) if status == 'robots'
                      else f'The publisher blocks automated checks (HTTP {status}). Open the page to review it.')
    return result(url, UNREACHABLE, str(error))


def pricing_terms(pages):
    """Combine the pricing statements from the pages already read."""
    evidence = {}
    for contents, source in pages:
        evidence = price_evidence(contents, source) | evidence
    return evidence


def upgrade_status(evidence, contents):
    return FREE_UPGRADES if evidence.get('upgrade') or UPGRADE.search(contents) else FREE_ONLY


def verified_row(actual, category, region, kind, served, free, source, status, price, fit, account):
    return {
        'Website': domain(actual), 'Submission URL': actual, 'Category': category,
        'Search region': region, 'Submission Type': kind,
        'Free evidence': free, 'Evidence URL': source, 'Status': status,
        'DA': None, 'PA': None, 'Spam score': None,
        'Verification': 'Live check', 'Checked on': date.today().isoformat(), 'Pricing status': price,
        'Locations served': list(served),
        'Submission route': 'Publisher account needed' if account else 'Direct submission page',
        'Match reason': ' · '.join(filter(None, (served.get(region, ''), fit))),
    }


BROAD_DIRECTORY = re.compile(r'\b(?:all (?:industries|business categories|sectors|kinds of business(?:es)?)|each industry'
                             r'|any (?:business category|industry|type of business)|every industry'
                             r'|جميع القطاعات|جميع الأنشطة)\b', re.I)


def assess_business(url, regions, category):
    if extract(url).domain in MAP_PROVIDERS:
        return result(url, INELIGIBLE, 'Search engines and map products are outside this search.')
    try:
        page, final = fetch_listing(url)
    except RequestException as error:
        return unavailable(url, error)
    if extract(final).domain in MAP_PROVIDERS:
        return result(final, INELIGIBLE, 'Search engines and map products are outside this search.')
    routes = [route for route in dict.fromkeys(business_routes(page, final)) if route != final]
    routes.sort(key=lambda route: not ACTION_PATH.search(urlsplit(route).path))
    pricing_page = next((urljoin(final, link['href']) for link in page.find_all('a', href=True)
                         if PRICING_LINK.fullmatch(link.get_text(' ', strip=True))
                         and domain(urljoin(final, link['href'])) == domain(final)), None)
    routes = routes[:2]
    body = text(page)
    problem = None
    pricing_text = None
    for candidate in [final, *routes]:
        try:
            target, actual = (page, final) if candidate == final else fetch_listing(candidate)
        except RequestException as error:
            problem = problem or unavailable(candidate, error)
            continue
        path = urlsplit(actual).path
        if domain(actual) != domain(final) or INFO_PATH.search(path):
            continue
        control = any(BUSINESS_ACTION.search(tag.get_text(' ', strip=True) or tag.get('value', ''))
                      for tag in target.select('button, input[type="submit"]'))
        route = ACTION_PATH.search(path)
        direct_action = (route and control) or ((route or control) and has_listing_form(target))
        account_required = candidate in routes and actual != final and has_account_form(target)
        if not direct_action and not account_required:
            if candidate in routes:
                problem = problem or result(actual, UNCONFIRMED, 'The site links to a submission page, but its form could not be read.')
            continue
        details = body if candidate == final else text(target)
        context = details + ' ' + body
        pages = [(details, actual)] + ([(body, final)] if candidate != final else [])

        def claim():
            for contents, source in pages:
                if match := free_statement(contents, FREE_PROFILE, FREE_BUSINESS, FREE_PLACEMENT):
                    return match, source
            return None, ''
        free, source = claim()
        if not free and pricing_page and pricing_page not in (actual, final):
            if pricing_text is None:
                try:
                    priced, priced_url = fetch_listing(pricing_page)
                    pricing_text = (text(priced), priced_url) if domain(priced_url) == domain(final) else ()
                except RequestException:
                    pricing_text = ()
            if pricing_text:
                pages.append(pricing_text)
                free, source = claim()
        terms = pricing_terms(pages)
        required = PAID.search(details) or NO_FREE_LISTING.search(context) or REQUIRED_PAYMENT.search(context)
        if required or terms.get('required'):
            proof = terms.get('required') or {'quote': required.group(), 'source': actual}
            if free:
                problem = result(actual, UNCONFIRMED, 'The publisher shows both free and required-payment terms.',
                                 evidence=proof['source'])
            else:
                problem = result(actual, PAID_ONLY, 'Payment is required: ' + proof['quote'], pricing=PRICE_PAID,
                                 evidence=proof['source'])
            continue
        if not free:
            if price := terms.get('price'):
                problem = result(actual, PAID_ONLY, 'Only a paid option is published: ' + price['quote'],
                                 pricing=PRICE_PAID, evidence=price['source'])
            else:
                problem = result(actual, UNCONFIRMED, 'Submission page found, but the publisher does not state that a listing is free.')
            continue
        served = served_locations(regions, [(page, actual), (target, actual)], context)
        price = upgrade_status(terms, context)
        if not served:
            problem = result(actual, UNCONFIRMED, 'Free submission page found, but it does not confirm the selected location.',
                             pricing=price, evidence=source)
            continue
        fit = industry_fit(category, context, BROAD_DIRECTORY)
        if not fit:
            problem = result(actual, UNCONFIRMED, f'Free submission page found, but {category.lower()} businesses are not confirmed.',
                             pricing=price, evidence=source)
            continue
        status = ('Free listing requires a publisher account' if account_required and not direct_action
                  else 'Business submission route found; publisher eligibility applies')
        row = verified_row(actual, category, next(iter(served)), BUSINESS_LISTING, served, free.group(), source,
                           status, price, fit, account_required and not direct_action)
        return result(actual, VERIFIED, 'Free submission found', row=row, pricing=price, evidence=source)
    return problem or result(final, NO_ROUTE, 'No business submission page was found on this site.')


# Each type has its own submission vocabulary and minimum form requirements.
SUBMISSION_OBJECTS = {
    'Directory Submission': r'websites?|sites?|directory listings?',
    'Article Submission': r'articles?',
    'Blog Submission': r'blogs?|blog feeds?',
    'Guest Posting': r'guest posts?|pitches?|article proposals?',
    'Social Bookmarking': r'bookmarks?|links?',
    'Classified Submission': r'classifieds?|classified ads?|ads?',
    'Profile Creation': r'(?:public |company |business )?profiles?',
    'PDF Submission': r'pdfs?|pdf documents?',
    'Image Submission': r'images?|photos?|pictures?',
    'Wiki Submission': r'wiki pages?|wiki articles?|wiki edits?',
}
UPLOAD_FORMATS = {
    'PDF Submission': r'\bpdf\b',
    'Image Submission': r'image/|\b(?:jpe?g|png|webp|gif)\b',
}
FREE_CONTENT = (
    r'\b(?:free (?:basic |standard |public )?(?:{object}|submission|publishing{uploads})'
    r'|(?:{action}) (?:for free|at no cost)'
    r'|(?:{object}) (?:is |are )?(?:free to (?:add|submit|upload|publish|post)|at no cost)'
    r'|no (?:submission|upload|posting|publication|publishing) fee'
    r'|(?:do not|don.t|never) (?:charge|(?:accept|take) (?:payment|money))(?! back)'
    r'|(?:submi\w+|contribut\w+|publish\w+) (?:is |are )?(?:completely |100% |totally )?(?:free of charge|free of cost))\b'
)
# Editors often publish guidelines and an email address in place of a form.
EDITORIAL_TYPES = {'Guest Posting', 'Article Submission', 'Blog Submission'}
GUIDELINES = re.compile(
    r'\b(?:write for (?:us|our)|guest (?:post(?:ing)?|blog(?:ging)?|author|contributor)s?(?: (?:guidelines|submissions?))?'
    r'|(?:submission|contributor|contribution|author|writers?.?) guidelines|become a (?:contributor|guest author)'
    r'|contribute (?:to (?:our|the)|an article)|submit (?:a |an |your )?(?:guest )?(?:post|article|blog)s?)\b', re.I)
ACCEPTS = re.compile(
    r'\b(?:we (?:accept|welcome|publish|are looking for|invite)|(?:send|email|submit|pitch) (?:us |your |an? |the )'
    r'|(?:to (?:submit|contribute|pitch)))', re.I)
EMAIL = re.compile(r'[\w.+-]+(?:@|\s?\[at\]\s?)[\w-]+(?:\.|\s?\[dot\]\s?)[a-z]{2,}', re.I)
OUTSIDE_FORM = re.compile(r'https?://(?:forms\.gle|docs\.google\.com/forms|(?:[\w-]+\.)?(?:typeform\.com|airtable\.com|jotform\.com|submittable\.com))/', re.I)
REQUIRED_PAYMENT = re.compile(
    r'\b(?:only paid (?:submissions?|uploads?|posts?|publishing)'
    r'|(?:payment|paid (?:plan|account|membership)) (?:is )?required (?:to (?:post|upload|submit|publish)|for (?:posting|uploads?|submissions?|publishing)))\b',
    re.I,
)
ACTION_WORDS = r'(?:add|apply to contribute|ask|claim|contribute|create|edit|leave|list|pitch|post|publish|share|start|submit|suggest|upload)'
TARGET_PREFIX = r'(?:(?:a|an|the|your|my|new|free|own) )*'


def submission_routes(page, url, action):
    for link in page.find_all('a', href=True):
        label = link.get_text(' ', strip=True) + ' ' + link.get('aria-label', '')
        if not action.search(label):
            continue
        try:
            target = urljoin(url, link['href']).split('#', 1)[0]
            parsed = urlsplit(target)
        except ValueError:
            continue
        if target != url and parsed.scheme in ('http', 'https') and domain(target) == domain(url):
            yield target


def submission_form(page, action, kind, path):
    for form in page.find_all('form'):
        labels = [form.get_text(' ', strip=True)]
        labels.extend(field.get(attr, '') for field in form.select('input, textarea, button')
                      for attr in ('name', 'value', 'aria-label', 'placeholder', 'accept'))
        if not action.search(' '.join(labels).replace('_', ' ').replace('-', ' ')) and not action.search(path):
            continue
        if kind in UPLOAD_FORMATS:
            upload = form.find('input', type='file')
            if upload and re.search(UPLOAD_FORMATS[kind], upload.get('accept') or ' '.join(labels), re.I):
                return True
        elif form.select_one('textarea, [contenteditable="true"], input[type="url"], input[name*="title"], input[name*="website"]'):
            return True
    return False


def documented_route(page, url):
    """Describe how editors ask for submissions on a guidelines page, or return ''."""
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
    path = re.sub(r'[-_/]+', ' ', urlsplit(url).path)
    if not GUIDELINES.search(f'{headings} {path}'):
        return ''
    contents = page.get_text(' ', strip=True)
    if not ACCEPTS.search(contents):
        return ''
    if page.select_one('a[href^="mailto:"]') or EMAIL.search(contents):
        return 'Email the editors'
    if any(OUTSIDE_FORM.match(tag.get('href') or tag.get('src') or '') for tag in page.select('a[href], iframe[src]')):
        return 'Linked submission form'
    return 'Contact form' if any(form.find('textarea') and not form.find(id='comment') for form in page.find_all('form')) else ''


BROAD_CONTENT = re.compile(r'\b(?:any (?:subject|topic|industry)|all (?:subjects|topics|industries))\b', re.I)


def assess_content(url, regions, category, kind):
    objects = SUBMISSION_OBJECTS[kind]
    action = rf'{ACTION_WORDS} {TARGET_PREFIX}(?:{objects})'
    action_pattern = re.compile(rf'\b(?:{action})\b', re.I)
    free_pattern = re.compile(FREE_CONTENT.format(
        object=objects, action=action, uploads='|hosting|uploads?' if kind in UPLOAD_FORMATS else ''), re.I)
    try:
        page, final = fetch_listing(url)
    except RequestException as error:
        return unavailable(url, error)
    editorial = kind in EDITORIAL_TYPES
    links = re.compile(f'{action_pattern.pattern}|{GUIDELINES.pattern}', re.I) if editorial else action_pattern
    routes = list(dict.fromkeys(submission_routes(page, final, links)))[:2]
    found = {final: documented_route(page, final)} if editorial else {}
    body = text(page)
    problem = None
    for candidate in (final, *routes):
        try:
            target, actual = (page, final) if candidate == final else fetch_listing(candidate)
        except RequestException as error:
            problem = problem or unavailable(candidate, error)
            continue
        if domain(actual) != domain(final):
            continue
        path = re.sub(r'[/_-]+', ' ', urlsplit(actual).path)
        if editorial and candidate != final:
            found[actual] = documented_route(target, actual)
        form = submission_form(target, action_pattern, kind, path)
        if not form and not found.get(actual):
            if candidate in routes and has_account_form(target):
                problem = problem or result(actual, UNCONFIRMED, 'The submission form is behind a sign-in page.')
            continue
        details = body if candidate == final else text(target)
        context = details + ' ' + body
        terms = pricing_terms([(details, actual), (body, final)])
        required = next(filter(None, (pattern.search(context) for pattern in (PAID, NO_FREE_LISTING, REQUIRED_PAYMENT))), None)
        if required or terms.get('required'):
            proof = terms.get('required') or {'quote': required.group(), 'source': actual}
            problem = result(actual, PAID_ONLY, 'Payment is required: ' + proof['quote'], pricing=PRICE_PAID,
                             evidence=proof['source'])
            continue
        free, source = free_statement(details, free_pattern), actual
        if not free:
            free, source = free_statement(body, free_pattern), final
        if not free:
            problem = result(actual, UNCONFIRMED, 'Submission form found, but the publisher does not state that it is free.' if form else
                             f'Submission guidelines found ({found[actual].lower()}), but the publisher does not state that it is free.')
            continue
        price = upgrade_status(terms, context)
        served = {}
        for region in regions:
            if region in CITY_REGIONS or (kind in LOCAL_SUBMISSION_TYPES and region != 'Global'):
                served.update(served_locations([region], [(page, final), (target, actual)], context))
            else:
                served[region] = 'Open to contributors worldwide' if region == 'Global' else f'No location limit found for {region}'
        if not served:
            problem = result(actual, UNCONFIRMED, 'Free submission form found, but it does not confirm the selected location.',
                             pricing=price, evidence=source)
            continue
        fit = industry_fit(category, context, BROAD_CONTENT)
        if not fit:
            problem = result(actual, UNCONFIRMED, f'Free submission form found, but {category.lower()} content is not confirmed.',
                             pricing=price, evidence=source)
            continue
        row = verified_row(actual, category, next(iter(served)), kind, served, free.group(), source,
                           'Submission form found; publisher eligibility applies' if form
                           else 'Submission guidelines found; editorial review applies', price, fit, False)
        if not form:
            row['Submission route'] = found[actual]
        return result(actual, VERIFIED, 'Free submission found', row=row, pricing=price, evidence=source)
    return problem or result(final, NO_ROUTE, f'No form for {kind.lower()} was found on this site.')


def assess(url, regions, category, kind):
    """Check one publisher page and explain the outcome."""
    if kind == BUSINESS_LISTING:
        return assess_business(url, regions, category)
    return assess_content(url, regions, category, kind)


def verify(item):
    url, region, category, kind = item
    return assess(url, (region,), category, kind)['row']

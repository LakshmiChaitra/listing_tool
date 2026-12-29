from listingfinder.upgrade import FREE_BUSINESS
import json, re
from datetime import date
from urllib.parse import unquote, urlsplit, urljoin
import tldextract
from bs4 import BeautifulSoup
from requests import RequestException
from listingfinder import page_facts as facts
from listingfinder.page_facts import DIRECTORY as DIRECTORY_HEADING
from listingfinder.brief import GENERAL, TERMS, Brief
from listingfinder.categories import CATEGORIES
from listingfinder.page_facts import Page
from listingfinder.paths import DATA
from listingfinder.pricing import INACTIVE_FREE, FREE, PRICE, PRICING_LINK, price_evidence
from listingfinder.public_web import fetch_html, fetch_permitted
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

# Verification statuses. Only LIVE counts toward a research target.
LIVE, PREVIOUS, ELIGIBLE, ACCESS_BLOCKED, UNVERIFIED, IRRELEVANT, REJECTED = (
    'Live verified', 'Previously verified', 'Eligible, submission needs review', 'Access blocked', 'Unverified',
    'Irrelevant', 'Rejected')

SUBMISSION_TYPES = json.loads((DATA / 'submission_types.json').read_text(encoding='utf-8'))
BUSINESS_LISTING = 'Business Listing'
LOCAL_SUBMISSION_TYPES = {BUSINESS_LISTING, 'Classified Submission'}
GLOBAL_SUBMISSION_TYPES = set(SUBMISSION_TYPES) - LOCAL_SUBMISSION_TYPES
MAP_PROVIDERS = {'google', 'bing'}


CITIES = json.loads((DATA / 'cities.json').read_text(encoding='utf-8'))
UAE = 'United Arab Emirates'
US_CITY_REGIONS = {f'{city}, {state}, USA' for state, cities in CITIES['USA'].items() for city in cities}
UAE_CITY_REGIONS = {f'{city}, {UAE}' for city in CITIES[UAE]}
CITY_REGIONS = US_CITY_REGIONS | UAE_CITY_REGIONS


def is_local(region):
    """A city or state, written as "Place, Country" or "City, State, Country"."""
    return ', ' in region


def country_of(region):
    return region.rsplit(', ', 1)[-1]


OPTIONAL_COST = re.compile(r'\bpaid (?:upgrades?|plans?|features?|additions?|promotions?|options?|extras?)|\bpremium\b|\boptional paid', re.I)


def reviewed_rows(category, regions, excluded, submission_type, *, paid=False):
    rows = []
    for record in json.loads((DATA / 'reviewed_listings.json').read_text(encoding='utf-8')):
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
            'Verification': PREVIOUS, 'Checked on': record['checked'],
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
    r'\b(?:no free (?:business |basic )?listings?|no free (?:submission |listing )?(?:tier|plan|option)|listings? (?:are|is) (?:not free|paid only)'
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
    r'|(?:add|submit|free|new|post)-?(?:listing|business|company)|list-?your-?business|biz-?listing|grow-your-business|(?:^|/)listings?/(?:new|add|create)'
    r'|eintragen|inscription|registrar|cadastr|aanmelden', re.I
)
LOGIN_PATH = re.compile(r'(?:^|/)(?:login|log-in|signin|sign-in|my-account|account|users?|auth|post)(?:[/._-]|$)', re.I)
INFO_PATH = re.compile(r'(?:^|/)(?:blog|news|articles?|help|support|guides?|reviews?|about|faq)(?:[/._-]|$)', re.I)
REGIONAL_MARKETS = {
    'USA': r'united states|usa|u\.s\.(?:a\.)?', 'United Kingdom': r'united kingdom|great britain|uk',
    'United Arab Emirates': r'united arab emirates|uae|dubai|abu dhabi|sharjah|ajman|fujairah|ras al khaimah|umm al quwain|الإمارات|الامارات|دبي|أبوظبي|أبو ظبي|الشارقة',
    'India': r'india|indian|bharat|भारत|मुंबई|दिल्ली|bengaluru|bangalore|mumbai|new delhi|hyderabad|chennai|pune|kolkata|ahmedabad|jaipur|surat|lucknow|kerala|gujarat|maharashtra',
    'Qatar': r'qatar|doha|قطر|الدوحة|دوحة',
    'Global': r'worldwide|world.?s (?:largest|leading|biggest) [\w ]{0,30}(?:directory|marketplace)|any country|all countries|every country|\d{2,3}\+? countries|across the (?:world|globe)|around the (?:world|globe)|businesses? globally|global (?:business|supplier|company) directory|international (?:business|supplier|company) directory|businesses from around the world|across multiple countries',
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


def matches_place(region, page, url, context):
    """Match "City, Country" or "City, State, Country" for places outside the built-in lists."""
    place, country = region.split(', ')[0], country_of(region)
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
    parsed = urlsplit(url)
    focus = f"{headings} {re.sub(r'[-_/.]+', ' ', unquote((parsed.hostname or '') + parsed.path))}"
    if not mentions_any((place, *PLACE_ALIASES.get(place, ())), focus):
        return False
    # Several countries can share a city name, so the page must also point to the right one.
    named = re.compile(r'(?<!\w)(?:' + REGIONAL_MARKETS.get(country, re.escape(country)) + r')(?!\w)', re.I)
    others = [name for name in region.split(', ')[1:]]
    return bool((parsed.hostname or '').endswith('.' + COUNTRY_DOMAINS.get(country, '?')) or mentions_any(others, focus + ' ' + context)
                or named.search(context.replace(place, ' ')))


PLACE_ALIASES = {'Bengaluru': ('Bangalore',), 'Bangalore': ('Bengaluru',), 'Mumbai': ('Bombay',), 'Kolkata': ('Calcutta',),
                 'Chennai': ('Madras',), 'Gurugram': ('Gurgaon',), 'Kochi': ('Cochin',), 'Mysuru': ('Mysore',), 'New Delhi': ('Delhi',)}


def matches_market(region, page, url, context):
    if is_local(region) and region not in CITY_REGIONS and not region.endswith(', USA'):
        return matches_place(region, page, url, context)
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


SEARCH_FORM = re.compile(r'\bsearch|\bfind\b|\bkeyword|\blooking for\b', re.I)
CALLBACK_FORM = re.compile(r'\b(?:request (?:a )?call ?back|call me back|enquir(?:e|y)|inquiry|book a demo|request (?:a )?(?:demo|quote))\b', re.I)
SUBMIT_CONTROL = 'button, input[type="submit"], input[type="button"], input[type="image"]'


def form_fields(form):
    return form.select('input:not([type="hidden"]):not([type="submit"]):not([type="button"]):not([type="image"]):not([type="reset"]), textarea, select')


def is_search_form(form):
    """A box such as "Category or business name" looks for listings. It does not take one."""
    if len(form_fields(form)) > 3:
        return False
    if form.get('role') == 'search' or form.select_one('input[type="search"]'):
        return True
    own = ' '.join([form.get('action', ''), form.get('id', ''), ' '.join(form.get('class') or []),
                    *(f"{tag.get_text(' ', strip=True)} {tag.get('value', '')} {tag.get('aria-label', '')}" for tag in form.select(SUBMIT_CONTROL))])
    return bool(SEARCH_FORM.search(re.sub(r'[_-]+', ' ', own)))


def is_callback_form(form):
    """The button decides: "Request callback" collects a sales lead, not a listing."""
    return any(CALLBACK_FORM.search(f"{tag.get_text(' ', strip=True)} {tag.get('value', '')}") for tag in form.select(SUBMIT_CONTROL))


def has_listing_form(page):
    for form in page.find_all('form'):
        if is_search_form(form) or is_callback_form(form):
            continue
        fields = form_fields(form)
        labels = [form.get_text(' ', strip=True)]
        labels.extend(field.get(attr, '') for field in fields for attr in ('aria-label', 'placeholder', 'name'))
        if fields and BUSINESS_FIELD.search(re.sub(r'[_-]+', ' ', ' '.join(labels))):
            return True
    return False


CATEGORY_SELECT = re.compile(r'categor|industr|sector|business type|type of business|select a service', re.I)
OPEN_CHOICE = re.compile(r'\b(?:others?|general|miscellaneous|all categories|any)\b', re.I)


def category_limit(soup, industries):
    """Name the choices when a listing form's category list leaves out the chosen industry."""
    words = [word for name in industries for word in CATS.get(name, ())] + [stem for name in industries for stem in INDUSTRY_STEMS.get(name, ())]
    if not words:
        return ''
    for form in soup.find_all('form'):
        if is_search_form(form) or is_callback_form(form) or len(form_fields(form)) < 4:
            continue
        for select in form.find_all('select'):
            options = [option.get_text(' ', strip=True) for option in select.find_all('option') if option.get('value') not in (None, '', '0')]
            label = re.sub(r'[_-]+', ' ', ' '.join([select.get('name', ''), select.get('id', ''), select.get('aria-label', ''),
                                                    next((option.get_text(' ', strip=True) for option in select.find_all('option')), '')]))
            # A short, complete list is a limit. Longer lists use too many wordings to judge.
            if 4 <= len(options) <= 40 and CATEGORY_SELECT.search(label) and not any(
                    OPEN_CHOICE.search(option) or any(word in option.casefold() for word in words) for option in options):
                return ', '.join(options[:4])
    return ''


INDUSTRY_STEMS = {'Manufacturing': ('manufactur', 'industr', 'engineer', 'machin', 'metal', 'supplier', 'factory', 'fabricat', 'exporter', 'b2b')}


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
COUNTRY_NAMES = {'India': r'india|indian|bharat|भारत', 'USA': r'united states|usa|u\.s\.a?\.?|america|american|nationwide',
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
    country = country_of(region)
    if not is_local(region):
        return ''
    parsed = urlsplit(url)
    headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
    focus = headings + ' ' + re.sub(r'[-_/]+', ' ', unquote((parsed.hostname or '') + parsed.path))
    if country not in (UAE, 'USA'):
        elsewhere = [name for state, cities in TERMS['states'].get(country, {}).items() for name in (state, *cities)]
        elsewhere = [name for name in (*elsewhere, *TERMS['places'].get(country, ())) if name not in region]
    elif country == UAE:
        elsewhere = [name for city, names in CITIES[UAE].items() if f'{city}, {UAE}' != region for name in (city, *names)]
    else:
        elsewhere = [*CITIES['USA'], *(city for cities in CITIES['USA'].values() for city in cities)]
    if elsewhere and mentions_any(elsewhere, focus):
        return ''
    named = re.search(r'(?<!\w)(?:' + COUNTRY_NAMES.get(country, re.escape(country)) + r')(?!\w)', focus, re.I)
    return country if named or (parsed.hostname or '').endswith('.' + COUNTRY_DOMAINS.get(country, '?')) else ''


COUNTRY_LIST = [name for name in json.loads((DATA / 'locations.json').read_text(encoding='utf-8'))]
ANY_COUNTRY = re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(name) for name in COUNTRY_LIST) + r')(?!\w)')


COUNTRY_ALIASES = {'UAE': UAE, 'United States': 'USA', 'UK': 'United Kingdom'}
NAMED_COUNTRY = re.compile(r'(?<!\w)(?:UAE|USA|United States|UK|' + ANY_COUNTRY.pattern.split('(?:', 1)[1])
HOST_COUNTRIES = {'india': 'India', 'bharat': 'India', 'pakistan': 'Pakistan', 'australia': 'Australia', 'canada': 'Canada',
                  'uae': UAE, 'qatar': 'Qatar', 'usa': 'USA'}


AFRICA = {'South Africa', 'Nigeria', 'Kenya', 'Egypt', 'Ghana', 'Ethiopia', 'Tanzania', 'Uganda', 'Morocco', 'Algeria', 'Tunisia', 'Rwanda', 'Zambia', 'Zimbabwe'}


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


def worldwide(pages, context):
    """The publisher says it takes businesses from any country, or lists many of them."""
    return bool(any(matches_market('Global', page, url, context) for page, url in pages)
                or len(set(ANY_COUNTRY.findall(context))) >= 15)


PART_OF_WORLD = re.compile(r'\b(?:europe(?:an)?|asian?|middle ?east(?:ern)?|africa[n]?|gcc|gulf|latin america[n]?|caribbean)\b', re.I)


def regional_only(pages):
    """A directory named for one part of the world, or for a few countries, is not a worldwide one."""
    for page, url in pages:
        title = page.title.get_text(' ', strip=True) if page.title else ''
        if re.search(r'\b(?:global|worldwide|international|world)\b', title, re.I):
            continue
        label = re.sub(r'(european?|asian?|middleeast|africa)', r' \1 ', extract(url).domain.replace('-', ' '))
        if PART_OF_WORLD.search(f'{title} {label}') or extract(url).suffix in ('eu', 'asia', 'africa') or 2 <= len(set(NAMED_COUNTRY.findall(title))) <= 8:
            return True
    return False


def local_only(region, pages):
    """Name the one city or state a directory is about when the search covers the whole country."""
    if region not in TERMS['states'] and region != 'USA':
        return ''
    places = {name for state, cities in TERMS['states'].get(region, {}).items() for name in (state, *cities)} | set(TERMS['places'].get(region, ()))
    if region == 'USA':
        places |= {*CITIES['USA'], *(city for cities in CITIES['USA'].values() for city in cities)}
    page, url = pages[-1]
    title = page.title.get_text(' ', strip=True) if page.title else ''
    label = extract(url).domain.replace('-', '').casefold()
    if re.search(r'(?<!\w)(?:' + COUNTRY_NAMES.get(region, re.escape(region)) + r')(?!\w)', title, re.I) or region.casefold() in label:
        return ''
    # Short names such as "Goa" also occur inside other words of an address.
    found = {name for name in places if mentions_any([name], title) or len(name) >= 5 and name.casefold().replace(' ', '') in label}
    return found.pop() if len(found) == 1 else ''


def served_locations(regions, pages, context):
    """Map each selected location the page covers to a short reason."""
    served = {}
    for region in regions:
        named = next(filter(None, (single_country(page, url) for page, url in pages)), '')
        if named and region.rsplit(', ', 1)[-1] != named or region == 'Global' and regional_only(pages) or local_only(region, pages):
            continue
        if any('africa' in extract(url).domain for _, url in pages) and region != 'Global' and country_of(region) not in AFRICA:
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
            elif not named and worldwide(pages, context):
                served[region] = f'Worldwide directory that also covers {region.split(", ")[0]}'
    return served


def industry_fit(industries, context, broad):
    """Explain why a general directory suits the chosen industries, or return ''."""
    chosen = [name for name in industries if name in CATS]
    if not chosen:
        return 'No industry limit found'
    if broad.search(context):
        return 'Open to all industries'
    present = {name for name, words in CATS.items()
               if any(re.search(r'\b' + re.escape(word) + r's?\b', context, re.I) for word in words)}
    if matched := [name for name in chosen if name in present]:
        return f'Mentions {matched[0].lower()} businesses'
    # A directory with this many sectors on one page is a general one.
    return 'Lists businesses across many industries' if len(present) >= 4 else ''


NEGATED = re.compile(r'\b(?:no|not|never|formerly|discontinued)\s+(?:an?\s+)?$', re.I)
UPGRADE = re.compile(r'\b(?:premium|featured|sponsored|gold|platinum) (?:business )?(?:listings?|plans?|packages?|profiles?|memberships?)\b', re.I)
VERIFIED, PAID_ONLY, UNCONFIRMED, NO_ROUTE, BLOCKED, GONE, UNREACHABLE, INELIGIBLE = (
    'verified', 'paid', 'unconfirmed', 'no route', 'blocked', 'gone', 'unreachable', 'ineligible')
UNCLEAR = 'unclear'
FREE_ONLY, FREE_UPGRADES, PRICE_PAID, PRICE_UNKNOWN = 'Free', 'Freemium', 'Paid', 'Unknown'
PRICE_MEMBERSHIP, PRICE_INVITATION = 'Membership required', 'Invitation required'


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


def result(url, outcome, reason, *, row=None, pricing=PRICE_UNKNOWN, evidence='', resource=False):
    return {'url': url, 'outcome': outcome, 'reason': reason, 'row': row, 'pricing': pricing,
            'evidence': evidence or url, 'resource': resource}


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


def verified_row(actual, category, region, kind, served, price, status, fit, route):
    today = date.today().isoformat()
    paid = price['status'] in (PRICE_PAID, PRICE_MEMBERSHIP, PRICE_INVITATION)
    return {
        'Website': domain(actual), 'Submission URL': actual, 'Category': category,
        'Search region': region, 'Submission Type': kind,
        'Free evidence': price['quote'] if not paid else '', 'Evidence URL': price['source'] or actual, 'Status': status,
        'DA': None, 'PA': None, 'Spam score': None,
        'Verification': LIVE, 'Checked on': today, 'Pricing status': price['status'],
        'Listing cost': price['cost'], 'Currency': price['currency'], 'Billing': price['billing'], 'Free limits': price['limits'],
        'Pricing evidence': price['quote'] or price['note'], 'Pricing evidence URL': price['source'], 'Pricing checked on': today if price['source'] else '',
        'Locations served': list(served), 'Industry fit': fit,
        'Submission route': route,
        'Match reason': ' · '.join(filter(None, (served.get(region, ''), fit))),
    }


BROAD_DIRECTORY = re.compile(r'\b(?:all (?:industries|business categories|sectors|types of business(?:es)?|kinds of business(?:es)?)|each industry'
                             r'|any (?:business category|industry|type of business|kind of business)|every (?:industry|sector|type of business)|across (?:all )?industries'
                             r'|businesses of (?:all|every|any) (?:kinds?|types?|sizes?)|جميع القطاعات|جميع الأنشطة)\b', re.I)
# Routes that only some research categories accept.
EXTRA_ROUTES = {
    'membership': r'(?:become (?:a |our )?(?:corporate |business |company )?member|join (?:the |our )?(?:chamber|association|council|federation|network|now|today|us)'
                  r'|membership (?:application|form|registration)|apply for (?:corporate )?membership|(?:join|apply)(?: now| online)?)',
    'supplier': r'(?:become (?:a |an )?(?:supplier|vendor|seller|merchant|provider)|(?:register|sign ?up|join|apply) as (?:a |an )?(?:supplier|vendor|seller|merchant|manufacturer|exporter|provider|company)'
                r'|(?:supplier|vendor|seller|manufacturer|exporter|company|business) (?:registration|sign ?up|application|account)|sell (?:on|with) (?!us\b)\w+|start selling|open (?:a |your )(?:store|shop|online store)'
                r'|list your (?:products|factory|services|catalog\w*)|add your (?:products|factory|catalog\w*))',
}
EXTRA_PATH = {'membership': r'member|join|apply', 'supplier': r'supplier|vendor|sell|merchant|regist|sign-?up|join'}
CONTACT_ROUTE = re.compile(
    r'\b(?:to (?:add|list|submit|register|include) (?:your |a )?(?:business|company|listing|organi[sz]ation)[^.!?]{0,60}(?:email|e-mail|contact|write to|call)'
    r'|(?:email|contact|write to) (?:us|our team|[\w.+-]+@[\w.-]+) to (?:add|list|submit|include|be listed|get listed))\b', re.I)
WEBSITE_FIELD = re.compile(r'web ?site|url|homepage|web address', re.I)
TIME_LIMITED = re.compile(r'\b(?:free (?:listing |basic listing )?for (?:the first |one |a |1 |\d+ )(?:year|month|\d+ months?|days?)|valid for (?:one|1) year)\b', re.I)


def action_patterns(brief):
    """The submission wording and paths this research category accepts."""
    extras = CATEGORIES[brief.category].routes
    if not extras:
        return BUSINESS_ACTION, ACTION_PATH
    return (re.compile('|'.join((BUSINESS_ACTION.pattern, *(rf'\b{EXTRA_ROUTES[name]}\b' for name in extras))), re.I),
            re.compile('|'.join((ACTION_PATH.pattern, *(rf'(?:^|/)[^/]*(?:{EXTRA_PATH[name]})' for name in extras))), re.I))


def find_routes(pages, action, action_path):
    """Rank same-site links whose label offers a business submission."""
    routes = {}
    for page in pages:
        for target, tag in page.links():
            label = ' '.join((tag.get_text(' ', strip=True), tag.get('aria-label', ''), tag.get('title', '')))[:160]
            if not action.search(label):
                continue
            parsed = urlsplit(target)
            if (target == page.url or parsed.scheme not in ('http', 'https') or domain(target) != domain(page.url)
                    or INFO_PATH.search(parsed.path)
                    or not (action_path.search(parsed.path) or LOGIN_PATH.search(parsed.path) or EXPLICIT_ACTION.search(label))):
                continue
            rank = (2 * bool(action_path.search(parsed.path)) + bool(EXPLICIT_ACTION.search(label))
                    - 2 * bool(re.search(r'claim|login|log-in|signin', parsed.path, re.I)))
            routes[target] = max(rank, routes.get(target, -9))
    return sorted(routes, key=lambda target: -routes[target])


def sitemap_routes(url):
    """Look for a submission page in the sitemap when no page links to one."""
    try:
        data, final = fetch_permitted(urljoin(url, '/sitemap.xml'))
    except RequestException:
        return []
    found = re.findall(r'<loc>\s*(?:<!\[CDATA\[)?\s*(https?://[^\s<\]]+)', data.decode('utf-8', 'replace'))
    return [link for link in found if domain(link) == domain(url) and re.search(
        r'/(?:add|submit|list|register)[-_]?(?:your[-_]?|a[-_]?|my[-_]?)?(?:business|company|listing)/?(?:$|\?)', link, re.I)][:2]


def form_details(soup):
    """Say whether a submission form takes a website address and whether it is guarded by a CAPTCHA."""
    fields = ' '.join(f"{field.get('name', '')} {field.get('placeholder', '')} {field.get('type', '')} {field.get('aria-label', '')}"
                      for field in soup.select('form input, form textarea'))
    return 'Yes' if WEBSITE_FIELD.search(fields) else 'Not stated'


CURRENCIES = {'$': 'USD', 'US$': 'USD', 'CA$': 'CAD', 'A$': 'AUD', '₹': 'INR', '€': 'EUR', '£': 'GBP'}


def listing_price(pages, extra=()):
    """Classify what a business pays to be published, from the publisher's own wording."""
    contents = [(page.text, page.url) for page in pages] + list(extra)
    price = {'status': PRICE_UNKNOWN, 'cost': None, 'currency': '', 'billing': '', 'limits': '', 'quote': '', 'source': '', 'note': ''}
    free = source = None
    for text_, address in contents:
        if free := free_statement(text_, FREE_PROFILE, FREE_BUSINESS, FREE_PLACEMENT):
            source = address
            break
    terms = pricing_terms(contents)
    required = terms.get('required')
    if not required:
        for text_, address in contents:
            if match := PAID.search(text_) or NO_FREE_LISTING.search(text_) or REQUIRED_PAYMENT.search(text_):
                required = {'quote': context_quote(match, text_), 'source': address}
                break
    offer = terms.get('price') or terms.get('upgrade')
    joined = ' '.join(text_ for text_, _ in contents)
    if offer and (amount := re.search(PRICE, offer['quote'], re.I)):
        symbol = re.search(r'US\$|CA\$|A\$|[$₹€£]|USD|AED|QAR|SAR|INR|EUR|GBP', amount.group(), re.I).group().upper()
        after = offer['quote'][amount.end():amount.end() + 40]
        cycle = re.search(r'per (week|month|year|annum|quarter)|/ ?(mo|month|yr|year)|(monthly|annual|annually|yearly|one[- ]time|lifetime)', after, re.I)
        price.update(cost=float(re.sub(r'[^\d.]', '', amount.group()).strip('.') or 0) or None, currency=CURRENCIES.get(symbol, symbol))
        if cycle:
            word = next(filter(None, cycle.groups())).lower()
            price['billing'] = {'mo': 'Monthly', 'month': 'Monthly', 'monthly': 'Monthly', 'week': 'Weekly', 'quarter': 'Quarterly',
                                'lifetime': 'One-time', 'one-time': 'One-time', 'one time': 'One-time'}.get(word, 'Yearly')
    if free and required:
        price.update(note='The publisher shows both free and required-payment terms.', quote=required['quote'], source=required['source'])
    elif free:
        limits = facts.statement(facts.FREE_LIMIT, joined)
        limited = TIME_LIMITED.search(joined)
        price.update(status=FREE_UPGRADES if offer or limited or UPGRADE.search(joined) else FREE_ONLY,
                     quote=free.group(), source=source, limits=limits)
    elif invitation := facts.INVITATION.search(joined):
        price.update(status=PRICE_INVITATION, quote=invitation.group(), source=pages[0].url)
    elif member := facts.MEMBERSHIP.search(joined):
        price.update(status=PRICE_MEMBERSHIP, quote=context_quote(member, joined), source=pages[0].url)
    elif required or terms.get('price'):
        proof = required or terms['price']
        price.update(status=PRICE_PAID, quote=proof['quote'], source=proof['source'])
    else:
        price.update(cost=None, currency='', billing='')
    return price


def context_quote(match, contents):
    return facts.clean(contents[max(0, match.start() - 45):match.end() + 85], 220)


def price_problem(price, brief):
    """Compare the published price with the user's preference. Returns (outcome, reason) or None."""
    status = price['status']
    if brief.pricing == 'free' and status not in (FREE_ONLY, FREE_UPGRADES):
        if status == PRICE_UNKNOWN:
            return UNCONFIRMED, price['note'] or 'Submission page found, but the publisher does not state that a listing is free.'
        return PAID_ONLY, f'{status}, and this search is for free listings: {price["quote"]}'
    if brief.pricing == 'paid' and status not in (PRICE_PAID, FREE_UPGRADES, PRICE_MEMBERSHIP):
        return (UNCONFIRMED, 'Submission page found, but no price is published.') if status == PRICE_UNKNOWN else (
            INELIGIBLE, 'Free listing, and this search is for paid listings.')
    return None


def category_problem(brief, pages, signals):
    """Apply the rules of the chosen research category."""
    category = CATEGORIES[brief.category]
    identity = ' '.join(f'{page.identity} {page.description}' for page in pages)
    if facts.FORMATION.search(identity) and not facts.DIRECTORY.search(identity):
        return 'This is a company registration or formation service, not a listing site.'
    if facts.BUSINESS_SALE.search(identity):
        return 'This site sells whole businesses. It does not list them for customers.'
    if facts.PRESS_RELEASE.search(identity) and not re.search(r'\bdirector(?:y|ies)\b', identity, re.I):
        return 'This is a press release service, not a listing site.'
    if facts.TEST_HOST.search(pages[0].host):
        return 'This is a test copy of a website.'
    host = pages[0].host
    government = bool(re.search(r'(?:^|\.)(?:gov|gouv|gob|nic)(?:\.|$)', host))
    if (facts.PROCUREMENT.search(identity) or government) and not (category.procurement or facts.DIRECTORY.search(identity)):
        return 'This is a government or procurement portal, not a business directory.'
    if category.accepts and not category.accepts.search(identity):
        return f'The site does not describe itself as {category.needs}.'
    return ''


def directory_type(pages, brief):
    identity = ' '.join(page.identity for page in pages)
    for label, pattern in (('Chamber of commerce', r'\bchambers?\b'), ('Association', r'\b(?:association|federation|council|guild|society)\b'),
                           ('Procurement portal', facts.PROCUREMENT.pattern), ('Exporter and importer directory', r'\b(?:export|import)\w*'),
                           ('Classifieds', r'\bclassifieds?\b'), ('Marketplace', r'\bmarketplace\b|\bsell(?:er|ing)\b'),
                           ('Industrial directory', r'\b(?:manufactur\w+|industrial|factor(?:y|ies))\b'), ('B2B directory', r'\bb2b\b|\bsuppliers?\b|\bwholesale'),
                           ('Yellow pages', r'yellow ?pages')):
        if re.search(pattern, identity, re.I):
            return label
    return 'Industry directory' if facts.sector_focus(pages[-1], BROAD_DIRECTORY) else 'Business directory'


def assess_business(url, regions, brief):
    if extract(url).domain in MAP_PROVIDERS:
        return result(url, INELIGIBLE, 'Search engines and map products are outside this search.')
    parsed = urlsplit(url)
    home_url = f'{parsed.scheme}://{parsed.netloc}/'
    missing = None
    try:
        page = Page(*fetch_listing(url))
    except RequestException as error:
        problem = unavailable(url, error)
        if problem['outcome'] != GONE or url.rstrip('/') == home_url.rstrip('/'):
            return problem
        # The page moved, but the directory may still be there.
        try:
            page, missing = Page(*fetch_listing(home_url)), problem
        except RequestException:
            return problem
    final = page.url
    if extract(final).domain in MAP_PROVIDERS:
        return result(final, INELIGIBLE, 'Search engines and map products are outside this search.')
    moved = f'{domain(url)} now leads to {domain(final)}.' if domain(url) != domain(final) else ''
    pages = [page]
    if urlsplit(final).path.strip('/') or urlsplit(final).query:
        parsed = urlsplit(final)
        try:
            home = Page(*fetch_listing(f'{parsed.scheme}://{parsed.netloc}/'))
            if domain(home.url) == domain(final):
                pages.append(home)
        except RequestException:
            pass
    home = pages[-1]
    stopped, aged = facts.activity(pages)
    if stopped:
        return result(final, INELIGIBLE, stopped)
    signals, examples = facts.directory_signals(pages, domain)
    action, action_path = action_patterns(brief)
    roundup = page.article or bool(facts.ABOUT_POSTING.search(page.headings) and INFO_PATH.search(page.path)) or bool(ROUNDUP_HEADING.search(page.headings))
    if problem := category_problem(brief, pages, signals):
        return result(final, INELIGIBLE, problem, resource=roundup)
    fits, focus = facts.sector_match(facts.sector_focus(home, BROAD_DIRECTORY), brief)
    if fits is False:
        return result(final, INELIGIBLE, focus)

    routes = find_routes(pages, action, action_path)
    if not routes and len(signals) >= 2:
        routes = sitemap_routes(final)
    candidates = [final, *(route for route in routes if route.rstrip('/') != final.rstrip('/'))][:5]
    problem, best, checked = None, None, []
    for candidate in candidates:
        try:
            target = page if candidate == final else Page(*fetch_listing(candidate))
        except RequestException as error:
            problem = problem or unavailable(candidate, error)
            continue
        if domain(target.url) != domain(final) or INFO_PATH.search(target.path) or target.article and not short_form_page(target, action_path):
            continue
        if facts.is_profile(target.path) or not_a_form_page(target):
            continue
        checked.append(target)
        kind = submission_kind(target, action, action_path, linked=candidate in routes, signals=signals)
        if kind and (best is None or kind[0] > best[0]):
            best = (*kind, target)
        if best and best[0] >= 3:
            break
        if (best is None or best[0] < 2) and len(candidates) < 8:
            # A landing page often links or posts to the real form, so follow it one step further.
            known = {address.rstrip('/') for address in candidates}
            deeper = [address for address in (*form_targets(target, action_path), *find_routes([target], action, action_path)) if address.rstrip('/') not in known][:2]
            candidates.extend(deeper)
            routes.extend(address for address in deeper if address not in routes)
    if best is None:
        contact = next((page for page in pages if CONTACT_ROUTE.search(page.text)), None)
        if contact and len(signals) >= 2:
            best = (1, 'Contact the publisher', False, contact)
    if best is None:
        if missing:
            return missing
        if roundup:
            return result(final, NO_ROUTE, 'This is an article or list, not a site that takes submissions.', resource=True)
        if signals and routes:
            return problem or result(final, UNCONFIRMED, 'The directory links to a submission page, but its form could not be read.')
        return problem or result(final, NO_ROUTE, 'No business submission page was found on this site.')

    strength, route, account, target = best
    if route in (LANDING, CALLBACK):
        return result(target.url, UNCONFIRMED, 'This page only collects a callback request.' if route == CALLBACK
                      else 'The page describes how to list a business, but no form or sign-up page was found.', evidence=target.url)
    if limited := category_limit(target.soup, brief.industries):
        return result(target.url, UNCONFIRMED, f'The form has no category for {brief.industry.lower()}. It offers {limited} and similar.', evidence=target.url)
    if not focus and (limited := facts.named_specialism(target)):
        fits, focus = facts.sector_match(limited, brief)
        if fits is False:
            return result(target.url, INELIGIBLE, focus)
    pages = list(dict.fromkeys([target, *pages]))
    extra = []
    pricing_url = next((address for item in pages for address, tag in item.links()
                        if PRICING_LINK.fullmatch(tag.get_text(' ', strip=True)) and domain(address) == domain(final)), '')
    price = listing_price(pages)
    if pricing_url and pricing_url not in [item.url for item in pages] and price['status'] not in (FREE_ONLY,):
        try:
            priced = Page(*fetch_listing(pricing_url))
            if domain(priced.url) == domain(final):
                extra.append((priced.text, priced.url))
                price = listing_price(pages, extra)
        except RequestException:
            pass
    # Without other signs of a directory, the publisher must at least offer a listing in its own words.
    if len(signals) < 2 and not (signals and strength >= 2) and price['status'] not in (FREE_ONLY, FREE_UPGRADES):
        return result(target.url, UNCLEAR, 'A registration page was found, but the site does not show that it publishes business listings.')
    if unsuited := price_problem(price, brief):
        return result(target.url, *unsuited, pricing=price['status'], evidence=price['source'] or target.url)
    context = ' '.join(item.text for item in pages)
    served = served_locations(regions, [(item.soup, item.url) for item in pages], context)
    evidence = price['source'] or target.url
    if not served:
        only = single_country(home.soup, home.url)
        if city := next(filter(None, (local_only(region, [(home.soup, home.url)]) for region in regions)), ''):
            return result(target.url, UNCONFIRMED, f'This directory is for {city}. It suits a business there, not the whole country.',
                          pricing=price['status'], evidence=evidence)
        chosen = {country_of(region) for region in regions}
        if only and only not in chosen and 'Global' not in chosen:
            return result(target.url, INELIGIBLE, f'This directory covers {only}, not the selected location.', pricing=price['status'], evidence=evidence)
        return result(target.url, UNCONFIRMED, f'Submission page found, but the directory covers {only} rather than businesses worldwide.' if only
                      else 'Submission page found, but it does not confirm the selected location.', pricing=price['status'], evidence=evidence)
    if fits is None:
        return result(target.url, UNCONFIRMED, focus, pricing=price['status'], evidence=evidence)
    fit = focus or industry_fit(brief.industries, context, BROAD_DIRECTORY)
    if not fit:
        return result(target.url, UNCONFIRMED, f'Submission page found, but {brief.industry.lower()} businesses are not confirmed.',
                      pricing=price['status'], evidence=evidence)
    if aged:
        return result(target.url, UNCONFIRMED, aged, pricing=price['status'], evidence=evidence)
    account = account or bool(facts.MEMBERSHIP.search(target.text)) and brief.category in ('associations', 'chambers')
    status = {'Direct submission page': 'Business submission route found; publisher eligibility applies',
              'Publisher account needed': 'Listing requires a publisher account'}.get(route, f'{route}; publisher eligibility applies')
    row = verified_row(target.url, brief.industry, next(iter(served)), BUSINESS_LISTING, served, price, status, fit, route)
    login = next((address for item in pages for address, tag in item.links() if ACCOUNT_PAGE.search(urlsplit(address).path)), '')
    row.update({
        'Directory name': directory_name(home), 'Homepage': home.url if len(pages) > 1 or not urlsplit(home.url).path.strip('/') else f'https://{home.host}/',
        'Directory type': directory_type([target, home], brief), 'Registration URL': login if domain(login) == domain(final) else '',
        'Pricing URL': pricing_url, 'Example listing': next(iter(examples), ''),
        'Website link supported': form_details(target.soup),
        'Requirements': facts.statement(facts.ELIGIBILITY, target.text), 'Instructions': facts.statement(facts.APPROVAL, target.text),
        'Contact': next(iter(dict.fromkeys(facts.CONTACT.findall(' '.join(item.text for item in pages)))), ''),
        'Evidence': [text for text in (*signals.values(), price['quote'] and f'Price wording: "{facts.clean(price["quote"], 200)}"',
                                       f'Submission page title: "{target.title or target.h1}"' if target.title or target.h1 else '', moved) if text],
        'Directory signals': len(signals), 'Route strength': strength,
    })
    return result(target.url, VERIFIED, 'Submission page confirmed', row=row, pricing=price['status'], evidence=row['Evidence URL'])


ACCOUNT_PAGE = re.compile(r'(?:^|/)(?:[\w-]*(?:log-?in|sign-?in|sign-?up|regist(?:er|ration))|my-?account|create-account)(?:[/.?]|$)', re.I)
LANDING, CALLBACK = 'Information page', 'Callback request only'


def form_targets(page, action_path):
    """Same-site addresses a page's own forms lead to, such as a "Sign up" button beside each plan. They are opened, never submitted."""
    found = []
    for form in page.soup.find_all('form', action=True):
        if form_fields(form):
            continue
        target = urljoin(page.url, form['action']).split('#', 1)[0]
        if domain(target) == domain(page.url) and action_path.search(urlsplit(target).path) and target not in found:
            found.append(target)
    return found


ROUNDUP_HEADING = re.compile(r'\b(?:\d{2,}\+?|top|best|list of|high[- ](?:da|authority))\b.{0,70}\b(?:sites|directories|websites|platforms|citations|sources|marketplaces|associations)\b', re.I)


def short_form_page(page, action_path):
    """Many WordPress sites mark every page as an article, including their submission form."""
    parts = page.path.strip('/').split('/')
    return len(parts) <= 2 and len(parts[-1]) <= 40 and bool(action_path.search(page.path)) \
        and (has_listing_form(page.soup) or has_account_form(page.soup) or page.scripted)


def not_a_form_page(page):
    """Archive pages and "top 20 sites" articles repeat submission wording without taking submissions."""
    return bool(re.search(r'/(?:tags?|author|archives?)/|/(?:top|best)-|/\d+-(?:best|top|free)', page.path, re.I) or ROUNDUP_HEADING.search(page.title))


def directory_name(home):
    if home.site_name:
        return home.site_name
    parts = [part.strip() for part in re.split(r'\s[|–—:-]\s', home.title) if part.strip()]
    label = extract(home.url).domain
    return next((part for part in parts if label.replace('-', '')[:6] in re.sub(r'\W', '', part.casefold())), parts[0] if parts and len(parts[0]) <= 60 else label)[:80]


def has_loose_form(soup):
    """Two or more fields that are not a search or callback box, inside a form or not."""
    if any(len(form_fields(form)) >= 2 and not is_search_form(form) and not is_callback_form(form) for form in soup.find_all('form')):
        return True
    return sum(not field.find_parent('form') and field.get('type') != 'search' for field in form_fields(soup)) >= 3


def submission_kind(target, action, action_path, *, linked, signals):
    """Judge how a page takes submissions. Returns (strength, route, account needed) or None."""
    soup = target.soup
    route = action_path.search(target.path)
    control = any(action.search(tag.get_text(' ', strip=True) or tag.get('value', ''))
                  for tag in soup.select('button, input[type="submit"], a[role="button"]'))
    if (route or control) and has_listing_form(soup):
        return 3, 'Direct submission page', False
    if any(OUTSIDE_FORM.match(tag.get('href') or tag.get('src') or '') for tag in soup.select('a[href], iframe[src]')) and action.search(target.headings):
        return 3, 'Linked submission form', False
    if (linked or route) and has_account_form(soup):
        return 2, 'Publisher account needed', True
    if route and control and has_loose_form(soup):
        return 3, 'Direct submission page', False
    titled = action.search(target.headings)
    if titled and (linked or route) and len(signals) >= 2:
        if any(is_callback_form(form) and form_fields(form) for form in soup.find_all('form')):
            return 1, CALLBACK, False
        if target.scripted:
            return 2, 'Submission page, form opens in the browser', False
        return 1, LANDING, False
    return None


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


def assess_content(url, regions, brief):
    kind = brief.submission_type
    objects = SUBMISSION_OBJECTS[kind]
    action = rf'{ACTION_WORDS} {TARGET_PREFIX}(?:{objects})'
    action_pattern = re.compile(rf'\b(?:{action})\b', re.I)
    free_pattern = re.compile(FREE_CONTENT.format(
        object=objects, action=action, uploads='|hosting|uploads?' if kind in UPLOAD_FORMATS else ''), re.I)
    try:
        first = Page(*fetch_listing(url))
    except RequestException as error:
        return unavailable(url, error)
    page, final = first.soup, first.url
    stopped, aged = facts.activity([first])
    if stopped:
        return result(final, INELIGIBLE, stopped)
    editorial = kind in EDITORIAL_TYPES
    first_problem = facts.editorial_problem(first) if editorial and kind == 'Guest Posting' else ''
    links = re.compile(f'{action_pattern.pattern}|{GUIDELINES.pattern}', re.I) if editorial else action_pattern
    routes = list(dict.fromkeys(submission_routes(page, final, links)))[:2]
    found = {final: documented_route(page, final)} if editorial and not first_problem else {}
    body = first.text
    problem = None
    for candidate in (final, *routes):
        try:
            read = first if candidate == final else Page(*fetch_listing(candidate))
        except RequestException as error:
            problem = problem or unavailable(candidate, error)
            continue
        target, actual = read.soup, read.url
        if domain(actual) != domain(final):
            continue
        if kind == 'Guest Posting' and (unsuited := first_problem if read is first else facts.editorial_problem(read)):
            problem = problem or result(actual, INELIGIBLE, unsuited, resource=read is first)
            continue
        path = re.sub(r'[/_-]+', ' ', urlsplit(actual).path)
        if editorial and candidate != final:
            found[actual] = documented_route(target, actual)
        form = submission_form(target, action_pattern, kind, path)
        if not form and not found.get(actual):
            if candidate in routes and has_account_form(target):
                problem = problem or result(actual, UNCONFIRMED, 'The submission form is behind a sign-in page.')
            continue
        details = read.text
        context = details + ' ' + body
        price = content_price([(details, actual), (body, final)], free_pattern)
        if unsuited := price_problem(price, brief):
            problem = result(actual, *unsuited, pricing=price['status'], evidence=price['source'] or actual)
            continue
        source = price['source'] or actual
        served = {}
        for region in regions:
            if is_local(region) or (kind in LOCAL_SUBMISSION_TYPES and region != 'Global'):
                served.update(served_locations([region], [(page, final), (target, actual)], context))
            else:
                served[region] = 'Open to contributors worldwide' if region == 'Global' else f'No location limit found for {region}'
        if not served:
            problem = result(actual, UNCONFIRMED, 'Submission form found, but it does not confirm the selected location.',
                             pricing=price['status'], evidence=source)
            continue
        fit = content_fit(brief, read)
        if not fit:
            problem = result(actual, UNCONFIRMED, f'Submission form found, but {brief.industry.lower()} content is not confirmed.',
                             pricing=price['status'], evidence=source)
            continue
        if aged:
            return result(actual, UNCONFIRMED, aged, pricing=price['status'], evidence=source)
        row = verified_row(actual, brief.industry, next(iter(served)), kind, served, price,
                           'Submission form found; publisher eligibility applies' if form
                           else 'Submission guidelines found; editorial review applies', fit,
                           'Direct submission page' if form else found[actual])
        row.update({
            'Directory name': directory_name(first), 'Homepage': f'https://{read.host}/', 'Directory type': kind,
            'Website link supported': form_details(target) if form else 'Not stated',
            'Requirements': facts.statement(facts.ELIGIBILITY, details), 'Instructions': facts.statement(facts.APPROVAL, details),
            'Contact': next(iter(facts.CONTACT.findall(details)), ''),
            'Evidence': [text for text in (f'Page title: "{read.title or read.h1}"' if read.title or read.h1 else '',
                                           facts.statement(facts.INVITES, details) and f'Invitation: "{facts.statement(facts.INVITES, details)}"',
                                           price['quote'] and f'Price wording: "{facts.clean(price["quote"], 200)}"') if text],
            'Directory signals': 2 + bool(form), 'Route strength': 3 if form else 2,
        })
        return result(actual, VERIFIED, 'Submission page confirmed', row=row, pricing=price['status'], evidence=source)
    return problem or result(final, NO_ROUTE, f'No form for {kind.lower()} was found on this site.')


CONTENT_SUBJECT = re.compile(
    r'\b(?:health\w*|medical|fitness|wellness|yoga|travel|abroad|parent\w*|baby|babies|famil(?:y|ies)|crypto\w*|bitcoin|\w*coin|blockchain|financ\w*|money|invest\w*|insurance|legal|law'
    r'|home improvement|construction\w*|home (?:and|&) living|homes?|garden\w*|architect\w*|archi\w*|interior|lifestyle|beauty|fashion|food|recipes?|cooking|restaurants?|cyber ?security|cybersecurity\w*'
    r'|data ?(?:engineer\w*|science)|developers?|programming|software development|photo\w*|slr\w*|educat\w*|schools?|teach\w*|students?|ed ?week|fiction|novelists?|writers helping'
    r'|gaming|games?|sports?|music|pets?|dogs?|cats?|real estate|property|automotive|cars?|oil|energy|agricultur\w*|weddings?|relationships?|dating|spiritual\w*|hr|human resources|recruit\w*|jobs?|jobicy'
    r'|manufactur\w*|marketing|advertising|seo)\b', re.I)
TOPIC_WORDS = re.compile(r'\b(?:topics?|cover(?:s|ing)?|categor(?:y|ies)|niches?|subjects?|(?:articles?|posts?|content|stories|tutorials|guides|writ(?:e|ing)|readers?|insights?) (?:\w+ ){0,4}(?:on|about|around|related to|in|interested|include)|such as|including)\b', re.I)
TOPIC_PIECE = re.compile(r'\s+(?:\w+ )?(?:articles?|(?:guest |blog )?posts?|content|stories|topics?|guides|tutorials|tips|ideas|insights)\b', re.I)
READERS = re.compile(r'\b(?:readers|audience) (?:\w+ ){1,3}$', re.I)
NOT_TOPIC_BEFORE = re.compile(r"\b(?:no|not|never|avoid|without|don.t|isn.t|reject\w*|overly|too)\b[^.!?]{0,40}$|\b(?:our|your|the|for) $", re.I)
NOT_TOPIC_AFTER = re.compile(r'[ -]?(?:friendly|optimi[sz]\w+|purposes?|copy|material\w*|team|department|speak|pitch\w*|message\w*|manager|guidelines|practices|value|benefits?|best|cookies|emails?|plugin|score|keywords?|rules|title|meta)\b', re.I)


def content_fit(brief, page):
    """The contributor page itself must ask for the topic. A menu link or a stray mention is not enough."""
    if brief.submission_type == 'Guest Posting' and brief.industry in CATS:
        own = '|'.join(re.escape(word) for word in (*brief.specific(), *CATS[brief.industry]))
        topic = re.compile(rf'(?<!\w)(?:{own})(?:s|ing|\w*)?(?!\w)', re.I)
        body = page.main_text()
        headline = f'{page.headings} {re.sub(r"[-_/.]+", " ", page.host + unquote(page.path))}'
        if topic.search(headline):
            return f'Covers {brief.industry.lower()}'
        # "Submit a travel guest post" names the site's subject, whatever its small print mentions.
        if CONTENT_SUBJECT.search(headline):
            return ''
        if BROAD_CONTENT.search(body):
            return 'Open to all industries'
        # "SEO-friendly articles" and "no marketing copy" are writing rules, not topics.
        for match in topic.finditer(body):
            before, after = body[max(0, match.start() - 90):match.start()], body[match.end():match.end() + 60]
            if NOT_TOPIC_BEFORE.search(before) or NOT_TOPIC_AFTER.match(after):
                continue
            if TOPIC_WORDS.search(before + ' ' + after) or TOPIC_PIECE.match(after) or READERS.search(before):
                return f'Asks for {brief.industry.lower()} content'
        return ''
    context = page.text
    named = [value for value in brief.specific() if re.search(r'(?<!\w)' + re.escape(value) + r'(?!\w)', context, re.I)]
    return f'Covers {named[0]}' if named else industry_fit(brief.industries, context, BROAD_CONTENT)


def content_price(contents, free_pattern):
    price = {'status': PRICE_UNKNOWN, 'cost': None, 'currency': '', 'billing': '', 'limits': '', 'quote': '', 'source': '', 'note': ''}
    terms = pricing_terms(contents)
    joined = ' '.join(text_ for text_, _ in contents)
    for text_, source in contents:
        match = next(filter(None, (pattern.search(text_) for pattern in (PAID, NO_FREE_LISTING, REQUIRED_PAYMENT))), None) or asserted(PAID_CONTENT, text_)
        if match or terms.get('required'):
            proof = terms.get('required') or {'quote': context_quote(match, text_), 'source': source}
            return price | {'status': PRICE_PAID, 'quote': proof['quote'], 'source': proof['source']}
    for text_, source in contents:
        if free := free_statement(text_, free_pattern):
            upgraded = terms.get('upgrade') or UPGRADE.search(joined)
            return price | {'status': FREE_UPGRADES if upgraded else FREE_ONLY, 'quote': free.group(), 'source': source}
    return price


PAID_CONTENT = re.compile(
    r'\b(?:(?:went|is now|are now) paid|(?:sponsored|paid) (?:posts?|content|articles?) (?:only|(?:start|cost|fee|price|rate)s?)|(?:editing|publishing|publication|placement|admin(?:istration)?|review) (?:fee|charge)s? (?:of|is|applies|apply)'
    r'|(?:charge|costs?) (?:a |an )?(?:small |nominal |one[- ]time )?(?:fee|\$\s?[1-9]\d*))\b', re.I)


def asserted(pattern, contents):
    """Find a statement the publisher does not deny, such as "we do not charge a fee"."""
    return next((match for match in pattern.finditer(contents) if not re.search(
        r"\b(?:no|not|never|don.t|doesn.t|without)\b[^.!?]{0,20}$", contents[max(0, match.start() - 34):match.start()], re.I)), None)


def as_brief(regions, category, kind):
    return Brief(regions=list(regions), submission_type=kind, industries=[category or GENERAL], pricing='free')


def assess(url, regions, brief, kind=None):
    """Check one publisher and explain the outcome. `brief` may be an industry name for a free-listing check."""
    if not isinstance(brief, Brief):
        brief = as_brief(regions, brief, kind)
    return (assess_business if brief.submission_type == BUSINESS_LISTING else assess_content)(url, regions, brief)


def verify(item):
    url, region, category, kind = item
    return assess(url, (region,), category, kind)['row']

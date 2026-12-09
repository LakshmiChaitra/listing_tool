from upgrade import FREE_BUSINESS
import json, re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import tldextract
from bs4 import BeautifulSoup
from requests import RequestException
from public_web import fetch_html
BASE=Path(__file__).parent
extract=tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
def domain(u):
    x=extract(u); return x.top_domain_under_public_suffix or x.domain

def fetch(u):
    data, final = fetch_html(u)
    return BeautifulSoup(data, 'html.parser'), final

def text(s):
    for tag in s(['script','style','noscript']): tag.decompose()
    return ' '.join(s.stripped_strings)
CATS={'Education':['education','learning','grammar','language','student','teacher','course','school'], 'Technology':['software','saas','developer','technology','artificial intelligence','api'], 'Healthcare':['health','medical','clinic','patient','therapy'], 'Finance':['finance','accounting','investment','insurance'], 'Real Estate':['property','real estate','housing'], 'Travel':['travel','hotel','tourism'], 'Marketing':['marketing','advertising','seo'], 'Manufacturing':['manufacturing','industrial','supplier'], 'Legal':['legal','lawyer','attorney'], 'Retail':['shop','store','products','shopping']}

SUBMISSION_TYPES = json.loads((BASE / 'submission_types.json').read_text(encoding='utf-8'))
BUSINESS_LISTING = 'Business Listing'
LOCAL_CITATION = 'Local Citation Submission'
BUSINESS_TYPES = {BUSINESS_LISTING, LOCAL_CITATION}
LOCAL_SUBMISSION_TYPES = BUSINESS_TYPES | {'Classified Submission'}
GLOBAL_SUBMISSION_TYPES = set(SUBMISSION_TYPES) - LOCAL_SUBMISSION_TYPES
MAP_PROVIDERS = {'google', 'bing'}


def reviewed_rows(category, website, regions, excluded, submission_type='', *, paid=False):
    categories = {category}
    if submission_type == 'Niche Directory Submission' and website == 'grammarworkout.com' and category == 'Education':
        categories.add('Technology')
    rows = []
    for record in json.loads((BASE / 'reviewed_listings.json').read_text()):
        price = record.get('paid_price')
        if paid != (price is not None):
            continue
        if paid and not (price['currency'] == 'USD' and 0 < price['cents'] < 500):
            continue
        region = record.get('region', 'Global')
        if region == 'USA' and record.get('state_sections'):
            region = next((selected for selected in regions if selected.endswith(', USA')), region)
        if submission_type and record['type'] != submission_type:
            continue
        if region not in regions and not (region == 'Global' and record['type'] in GLOBAL_SUBMISSION_TYPES):
            continue
        key = domain(record['url'])
        age = (date.today() - date.fromisoformat(record['checked'])).days
        if key in excluded or not 0 <= age <= (30 if paid else 90) or not (
            record.get('all_industries') or categories.intersection(record['industries'])
        ):
            continue
        row = {
            'Website': key, 'Submission URL': record['submit'], 'Category': category or 'General Business',
            'Search region': region, 'Submission Type': record['type'],
            'Evidence URL': record['source'],
            'Status': 'Publisher review; live availability and eligibility pending',
            'DA': None, 'PA': None, 'Spam score': None,
        }
        evidence = f"Publisher review ({record['checked']}): {record['evidence']} {record['requirements']}"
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
BUSINESS_ACTION = re.compile(
    r'\b(?:(?:add|list|claim|register|submit|create) (?:your |a |an |my |new |this |the )?'
    r'(?:business|company|supplier)(?: (?:profile|listing))?'
    r'|(?:add|claim|create) (?:your |a |an |new )?(?:free |business |company )?listing'
    r'|(?:apply for|join) (?:a |our |the )?(?:free |basic |business |supplier )*(?:listing|directory|supplier list)'
    r'|(?:add|post) (?:a )?new business|get (?:your (?:business|company) )?listed|list (?:yourself|for free)'
    r'|(?:أضف|إضافة|اضف|أدرج|سجل|سجّل|تسجيل)\s+(?:شركتك|شركة|نشاطك|نشاط|عملك|مؤسستك))\b', re.I
)
FREE_PROFILE = re.compile(
    r'\b(?:free (?:basic |standard )?(?:(?:business|company|supplier|directory) )?(?:listing|profile)s?'
    r'|(?:add|list|claim|register) (?:your |a |the )?(?:business|company|supplier|listing|profile)'
    r'(?: listing| profile)? (?:for free|at no (?:cost|charge))'
    r'|(?:listing|profile) (?:is |are )?(?:free|at no (?:cost|charge))'
    r'|(?:إدراج|إضافة|تسجيل|أضف|اضف|أدرج|سجل|سجّل)\s+(?:شركتك|شركة|نشاطك|نشاط|عملك|مؤسستك)?'
    r'\s*(?:مجان[ً]?ا[ً]?|مجاني[ة]?|بدون رسوم))\b', re.I
)
BUSINESS_FIELD = re.compile(
    r'\b(?:(?:business|company|supplier)\s*(?:name|details|website|address|category)'
    r'|(?:اسم|عنوان|موقع)\s+(?:الشركة|النشاط|المؤسسة))\b', re.I
)
ACTION_PATH = re.compile(
    r'(?:^|/)(?:add|claim|submit|list|register|signup|sign-up|create|apply|join|get-listed|free-listing|post-new-business)'
    r'(?:[/._-]|$)|(?:business|company|supplier)[_-]?(?:registration|listing|submission|signup|sign-up)', re.I
)
INFO_PATH = re.compile(r'(?:^|/)(?:blog|news|articles?|help|support|guides?|reviews?|about|faq)(?:[/._-]|$)', re.I)
REGIONAL_MARKETS = {
    'USA': r'united states|usa|u\.s\.(?:a\.)?', 'United Kingdom': r'united kingdom|great britain|uk',
    'United Arab Emirates': r'united arab emirates|uae|dubai|abu dhabi|sharjah|ajman|fujairah|ras al khaimah|umm al quwain|الإمارات|الامارات|دبي|أبوظبي|أبو ظبي|الشارقة',
    'Qatar': r'qatar|doha|قطر|الدوحة|دوحة',
    'Global': r'worldwide|across the world|global (?:business|supplier) directory|international (?:business|supplier) directory',
}


def matches_market(region, page, url, context):
    if region.endswith(', USA'):
        state = region.removesuffix(', USA')
        market = re.escape(state)
        headings = ' '.join(tag.get_text(' ', strip=True) for tag in page.select('title, h1, h2'))
        context = headings + ' ' + (urlsplit(url).hostname or '').replace('-', ' ')
    else:
        market = REGIONAL_MARKETS.get(region, re.escape(region))
    return bool(re.search(r'(?<!\w)(?:' + market + r')(?!\w)', context, re.I))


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
                and domain(target) == domain(url) and ACTION_PATH.search(parsed.path)
                and not INFO_PATH.search(parsed.path)):
            yield target


def has_listing_form(page):
    for form in page.find_all('form'):
        fields = form.select('input:not([type="hidden"]), textarea, select')
        labels = [form.get_text(' ', strip=True)]
        labels.extend(field.get(attr, '') for field in fields for attr in ('aria-label', 'placeholder'))
        if fields and BUSINESS_FIELD.search(' '.join(labels)):
            return True
    return False


def verify_business(url, region, category, submission_type):
    from metrics import score

    if submission_type == BUSINESS_LISTING and extract(url).domain in MAP_PROVIDERS:
        return None
    try:
        page, final = fetch(url)
    except RequestException:
        return None
    if submission_type == BUSINESS_LISTING and extract(final).domain in MAP_PROVIDERS:
        return None
    routes = list(dict.fromkeys(business_routes(page, final)))[:2]
    body = text(page)
    free_listing = FREE_PROFILE.search(body) or FREE_BUSINESS.search(body)
    for candidate in [final, *routes]:
        try:
            target, actual = (page, final) if candidate == final else fetch(candidate)
        except RequestException:
            continue
        path = urlsplit(actual).path
        if domain(actual) != domain(final) or INFO_PATH.search(path):
            continue
        control = any(BUSINESS_ACTION.search(tag.get_text(' ', strip=True) or tag.get('value', ''))
                      for tag in target.select('button, input[type="submit"]'))
        route = ACTION_PATH.search(path)
        direct_action = (route and control) or ((route or control) and has_listing_form(target))
        if not direct_action:
            continue
        details = body if candidate == final else text(target)
        free = FREE_PROFILE.search(details) or FREE_BUSINESS.search(details)
        if not free and candidate in routes:
            free = free_listing
        context = details + ' ' + body
        if not free or PAID.search(details) or NO_FREE_LISTING.search(context):
            continue
        if not matches_market(region, page, actual, context) and not matches_market(region, target, actual, context):
            continue
        broad_directory = re.search(r'\b(?:all (?:industries|business categories|sectors)|each industry|any business category'
                                    r'|جميع القطاعات|جميع الأنشطة)\b', context, re.I)
        if category in CATS and not broad_directory and not any(
            re.search(r'\b' + re.escape(word) + r's?\b', context, re.I) for word in CATS[category]
        ):
            continue
        row = {
            'Website': domain(actual), 'Submission URL': actual, 'Category': category,
            'Search region': region, 'Submission Type': submission_type,
            'Free evidence': free.group(), 'Evidence URL': actual if free is not free_listing else final,
            'Status': 'Business submission route found; publisher eligibility applies',
            'DA': None, 'PA': None, 'Spam score': None,
        }
        row.update(score(target, actual, row))
        return row
    return None


# Each type has its own submission vocabulary and minimum form requirements.
SUBMISSION_OBJECTS = {
    'Directory Submission': r'websites?|sites?|directory listings?',
    'Article Submission': r'articles?',
    'Blog Submission': r'blogs?|blog feeds?',
    'Guest Posting': r'guest posts?|pitches?|article proposals?',
    'Web 2.0 Submission': r'blogs?|websites?',
    'Social Bookmarking': r'bookmarks?|links?',
    'Classified Submission': r'classifieds?|classified ads?|ads?',
    'Profile Creation': r'(?:public |company |business )?profiles?',
    'Forum Submission': r'(?:forum )?(?:threads?|discussions?)',
    'Q&A Submission': r'questions?|answers?',
    'Blog Commenting': r'(?:blog )?comments?|repl(?:y|ies)',
    'Press Release Submission': r'press releases?',
    'PDF Submission': r'pdfs?|pdf documents?',
    'PPT Submission': r'(?:powerpoint )?(?:presentations?|slides?)|pptx?',
    'Image Submission': r'images?|photos?|pictures?',
    'Wiki Submission': r'wiki pages?|wiki articles?|wiki edits?',
    'Niche Directory Submission': r'resources?|apps?|products?|tools?|directory listings?',
}
UPLOAD_FORMATS = {
    'PDF Submission': r'\bpdf\b',
    'PPT Submission': r'\b(?:pptx?|powerpoint|application/vnd\.openxmlformats-officedocument\.presentationml\.presentation)\b',
    'Image Submission': r'image/|\b(?:jpe?g|png|webp|gif)\b',
}
FREE_CONTENT = (
    r'\b(?:free (?:basic |standard |public )?(?:{object}|submission|publishing|hosting|uploads?)'
    r'|(?:{action}) (?:for free|at no cost)'
    r'|(?:{object}) (?:is |are )?(?:free to (?:add|submit|upload|publish|post)|at no cost)'
    r'|no (?:submission|upload|posting) fee)\b'
)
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


def verify(item):
    from metrics import score

    url, region, category, kind = item
    if kind in BUSINESS_TYPES:
        return verify_business(url, region, category, kind)
    objects = SUBMISSION_OBJECTS.get(kind)
    if not objects:
        return None
    action = rf'{ACTION_WORDS} {TARGET_PREFIX}(?:{objects})'
    action_pattern = re.compile(rf'\b(?:{action})\b', re.I)
    free_pattern = re.compile(FREE_CONTENT.format(object=objects, action=action), re.I)
    try:
        page, final = fetch(url)
    except RequestException:
        return None
    routes = list(dict.fromkeys(submission_routes(page, final, action_pattern)))[:2]
    body = text(page)
    for candidate in (final, *routes):
        try:
            target, actual = (page, final) if candidate == final else fetch(candidate)
        except RequestException:
            continue
        if domain(actual) != domain(final):
            continue
        path = re.sub(r'[/_-]+', ' ', urlsplit(actual).path)
        if not submission_form(target, action_pattern, kind, path):
            continue
        details = body if candidate == final else text(target)
        context = details + ' ' + body
        free = free_pattern.search(context)
        # A public comment form is already evidence of a free posting route.
        if (not free and kind != 'Blog Commenting') or any(
            pattern.search(context) for pattern in (PAID, NO_FREE_LISTING, REQUIRED_PAYMENT)
        ):
            continue
        if kind in LOCAL_SUBMISSION_TYPES and region != 'Global' and not matches_market(region, page, actual, context):
            continue
        broad = re.search(r'\b(?:any (?:subject|topic|industry)|all (?:subjects|topics|industries))\b', context, re.I)
        if category in CATS and not broad and not any(
            re.search(r'\b' + re.escape(word) + r's?\b', context, re.I) for word in CATS[category]
        ):
            continue
        row = {
            'Website': domain(actual), 'Submission URL': actual, 'Category': category,
            'Search region': region, 'Submission Type': kind,
            'Free evidence': free.group() if free else 'Public comment form available',
            'Evidence URL': actual if not free or free.start() < len(details) else final,
            'Status': 'Submission form found; publisher eligibility applies',
            'DA': None, 'PA': None, 'Spam score': None,
        }
        row.update(score(target, actual, row))
        return row
    return None

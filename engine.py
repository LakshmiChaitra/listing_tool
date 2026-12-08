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
PUBLISHING_TYPES = {'Article Submission', 'PDF Submission'}
MAP_PROVIDERS = {'google', 'bing'}


def reviewed_rows(category, website, regions, excluded, submission_type='', *, paid=False):
    categories = {category}
    if website == 'grammarworkout.com' and category == 'Education':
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
        if region not in regions and not (region == 'Global' and submission_type in PUBLISHING_TYPES):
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
FREE=re.compile(r'\b(?:free (?:basic |business |directory |standard )?(?:listing|submission|profile)|(?:list|add|submit|register|claim) (?:your |a )?(?:business|website|site|product|tool|listing|company) (?:for free|free)|no (?:listing |submission )?fee|free to (?:list|submit))\b',re.I)
ACTION=re.compile(r'add|submit|list your|claim|register|sign up|join',re.I)
PAID = re.compile(
    r'(?:listing|submission|membership) (?:fee|cost) (?:of |is )?(?:\$|QAR|AED)\s*(?:[1-9]\d*|0\.\d*[1-9])'
    r'|paid listings only|paid membership required|subscription required', re.I
)
NO_FREE_LISTING = re.compile(
    r'\b(?:no free (?:business |basic )?listings?|listings? (?:are|is) (?:not free|paid only)'
    r'|only paid (?:business )?listings?|(?:payment|paid plan) required (?:to list|to publish)'
    r'|(?:لا يوجد|لا يتوفر|لا نوفر)\s+(?:أي\s+)?(?:إدراج|إضافة|تسجيل)\s+مجاني)\b', re.I
)
EDUCATION_FREE = re.compile(
    r'\b(?:free (?:resource|app) submissions?|(?:submit|add|contribute) (?:your |a |an )?'
    r'(?:learning resources?|educational resources?|teaching materials?|(?:language learning )?app) (?:for free|at no cost))\b',
    re.I,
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


def verify(item):
    from metrics import score
    u, region, category, submission_type = item
    if submission_type in BUSINESS_TYPES:
        return verify_business(u, region, category, submission_type)
    terms = SUBMISSION_TYPES.get(submission_type, '').split('|') if submission_type else ()
    try:
        s,final=fetch(u); links=[]
        for a in s.find_all('a',href=True):
            label=a.get_text(' ',strip=True); link=urljoin(final,a['href'])
            if (ACTION.search(label) or any(term in label.lower() for term in terms)) and domain(link)==domain(final) and urlsplit(link).scheme in ('http','https'): links.append(link)
        for candidate in dict.fromkeys([final]+links[:4]):
            try:
                p,actual=fetch(candidate) if candidate!=final else (s,final)
                title=p.title.get_text(' ',strip=True) if p.title else domain(actual)
                body=text(p)
                lowered = body.lower()
                if category in CATS and not any(re.search(r'\b' + re.escape(word) + r's?\b', lowered)
                                                for word in CATS[category]):
                    continue
                if terms and not any(term in lowered for term in terms):
                    continue
                m=FREE_BUSINESS.search(body)
                if not m and category == 'Education':
                    m = EDUCATION_FREE.search(body)
                if not m and terms:
                    m = FREE.search(body)
                route = re.search(r'add|submit|claim|register|listing|upload|contribut|write|post|signup|join|create',
                                  urlsplit(actual).path, re.I)
                action = p.find('form') or any(ACTION.search(a.get_text(' ',strip=True)) for a in p.find_all('a'))
                if m and not PAID.search(body) and not NO_FREE_LISTING.search(body) and action and (route or terms):
                    evidence=body[max(0,m.start()-55):m.end()+85]
                    row = {'Website':domain(actual),'Submission URL':actual,'Category':category,'Search region':region,'Free evidence':evidence,'Status':'Free option indicated; eligibility and checkout not tested','Opportunity score':60+ (20 if category!='General Business' else 0)+ (10 if ACTION.search(urlsplit(actual).path) else 0),'DA':None,'PA':None,'Spam score':None}
                    row['Submission Type'] = submission_type or ('Niche Directory Submission' if EDUCATION_FREE.search(evidence) else 'Business Listing')
                    row.update(score(p, actual, row))
                    return row
            except Exception: continue
    except Exception: pass
    return None

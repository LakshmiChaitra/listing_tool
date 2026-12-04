from upgrade import FREE_BUSINESS
import json, re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import tldextract
from bs4 import BeautifulSoup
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


def reviewed_rows(category, website, regions, excluded, submission_type=''):
    categories = {category}
    if website == 'grammarworkout.com' and category == 'Education':
        categories.add('Technology')
    rows = []
    for record in json.loads((BASE / 'reviewed_listings.json').read_text()):
        region = record.get('region', 'Global')
        if (region != 'Global' and region not in regions) or (submission_type and record['type'] != submission_type):
            continue
        key = domain(record['url'])
        age = (date.today() - date.fromisoformat(record['checked'])).days
        if key in excluded or not 0 <= age <= 90 or not categories.intersection(record['industries']):
            continue
        rows.append({
            'Website': key, 'Submission URL': record['submit'], 'Category': category,
            'Search region': region, 'Submission Type': record['type'],
            'Free evidence': f"Publisher review ({record['checked']}): {record['evidence']} {record['requirements']}",
            'Evidence URL': record['source'],
            'Status': 'Publisher review; live availability and eligibility pending',
            'DA': None, 'PA': None, 'Spam score': None,
        })
    return rows
FREE=re.compile(r'\b(?:free (?:basic |business |directory |standard )?(?:listing|submission|profile|account)|(?:list|add|submit|register|claim) (?:your |a )?(?:business|website|site|product|tool|listing|company) (?:for free|free)|no (?:listing |submission )?fee|free to (?:list|submit|join|register))\b',re.I)
ACTION=re.compile(r'add|submit|list your|claim|register|sign up|join',re.I)
PAID=re.compile(r'(?:listing|submission|membership) (?:fee|cost) (?:of |is )?\$|paid listings only|paid membership required|subscription required',re.I)
EDUCATION_FREE = re.compile(
    r'\b(?:free (?:resource|app) submissions?|(?:submit|add|contribute) (?:your |a |an )?'
    r'(?:learning resources?|educational resources?|teaching materials?|(?:language learning )?app) (?:for free|at no cost))\b',
    re.I,
)
def verify(item):
    from metrics import score
    u, region, category, submission_type = item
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
                if m and not PAID.search(body) and action and (route or terms):
                    evidence=body[max(0,m.start()-55):m.end()+85]
                    row = {'Website':domain(actual),'Submission URL':actual,'Category':category,'Search region':region,'Free evidence':evidence,'Status':'Free option indicated; eligibility and checkout not tested','Opportunity score':60+ (20 if category!='General Business' else 0)+ (10 if ACTION.search(urlsplit(actual).path) else 0),'DA':None,'PA':None,'Spam score':None}
                    row['Submission Type'] = submission_type or ('Niche Directory Submission' if EDUCATION_FREE.search(evidence) else 'Business Listing')
                    row.update(score(p, actual, row))
                    return row
            except Exception: continue
    except Exception: pass
    return None

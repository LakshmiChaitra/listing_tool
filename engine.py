from upgrade import FREE_BUSINESS
import json, re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import requests, tldextract
from bs4 import BeautifulSoup
BASE=Path(__file__).parent
extract=tldextract.TLDExtract(cache_dir=None, suffix_list_urls=())
def domain(u):
    x=extract(u); return x.top_domain_under_public_suffix or x.domain

def fetch(u):
    if urlsplit(u).scheme not in ('http','https'): raise ValueError('HTTP(S) only')
    with requests.get(u,timeout=6,headers={'User-Agent':'Mozilla/5.0 ListingFinder/1.0'},stream=True) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data)>1500000: break
        return BeautifulSoup(bytes(data),'html.parser'),response.url

def text(s):
    for tag in s(['script','style','noscript']): tag.decompose()
    return ' '.join(s.stripped_strings)
CATS={'Education':['education','learning','grammar','language','student','teacher','course','school'], 'Technology':['software','saas','developer','technology','artificial intelligence','api'], 'Healthcare':['health','medical','clinic','patient','therapy'], 'Finance':['finance','accounting','investment','insurance'], 'Real Estate':['property','real estate','housing'], 'Travel':['travel','hotel','tourism'], 'Marketing':['marketing','advertising','seo'], 'Manufacturing':['manufacturing','industrial','supplier'], 'Legal':['legal','lawyer','attorney'], 'Retail':['shop','store','products','shopping']}

def reviewed_rows(category, website, regions, excluded):
    if 'Global' not in regions:
        return []
    categories = {category}
    if website == 'grammarworkout.com' and category == 'Education':
        categories.add('Technology')
    rows = []
    for record in json.loads((BASE / 'reviewed_listings.json').read_text()):
        key = domain(record['url'])
        age = (date.today() - date.fromisoformat(record['checked'])).days
        if key in excluded or not 0 <= age <= 90 or not categories.intersection(record['industries']):
            continue
        rows.append({
            'Website': key, 'Submission URL': record['submit'], 'Category': category,
            'Search region': 'Global',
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
    u,region,category=item
    try:
        s,final=fetch(u); links=[]
        for a in s.find_all('a',href=True):
            label=a.get_text(' ',strip=True); link=urljoin(final,a['href'])
            if ACTION.search(label) and domain(link)==domain(final) and urlsplit(link).scheme in ('http','https'): links.append(link)
        for candidate in dict.fromkeys([final]+links[:4]):
            try:
                p,actual=fetch(candidate) if candidate!=final else (s,final)
                title=p.title.get_text(' ',strip=True) if p.title else domain(actual)
                body=text(p); m=FREE_BUSINESS.search(body)
                if not m and category == 'Education':
                    m = EDUCATION_FREE.search(body)
                if m and not PAID.search(body) and (re.search(r'add|submit|claim|register|listing',urlsplit(actual).path,re.I) and (p.find('form') or any(ACTION.search(a.get_text(' ',strip=True)) for a in p.find_all('a')))):
                    evidence=body[max(0,m.start()-55):m.end()+85]
                    row = {'Website':domain(actual),'Submission URL':actual,'Category':category,'Search region':region,'Free evidence':evidence,'Status':'Free option indicated; eligibility and checkout not tested','Opportunity score':60+ (20 if category!='General Business' else 0)+ (10 if ACTION.search(urlsplit(actual).path) else 0),'DA':None,'PA':None,'Spam score':None}
                    row.update(score(p, actual, row))
                    return row
            except Exception: continue
    except Exception: pass
    return None

from datetime import date
from urllib.parse import urlsplit
import re

def score(page,url,row):
    title=bool(page.title and page.title.get_text(strip=True))
    desc=bool(page.find('meta',attrs={'name':re.compile('^description$',re.I)}))
    robots=' '.join(x.get('content','') for x in page.find_all('meta',attrs={'name':re.compile('^(robots|googlebot)$',re.I)})).lower()
    noindex='noindex' in robots or 'none' in robots.split(',')
    links=page.find_all('a',href=True)
    body=' '.join(page.stripped_strings)
    https=urlsplit(url).scheme=='https'
    quality=25*https+20*title+15*desc+25*(not noindex)+15*(len(body)>300)
    evidence=bool(row.get('Free evidence'))
    action=bool(page.find('form') or any(re.search(r'add|submit|claim|register|list your',a.get_text(' ',strip=True),re.I) for a in links))
    page_score=30*title+20*desc+20*(not noindex)+20*action+10*evidence
    risk=25*(not https)+20*(not title)+20*noindex+15*(len(body)<200)+20*(len(links)>200 and len(body)<2000)
    return {'Site quality':quality,'Page readiness':page_score,'Risk indicators':risk,'Score date':date.today().isoformat(),'Score evidence':f'HTTPS={https}; title={title}; description={desc}; noindex meta={noindex}; submission action={action}; free evidence={evidence}; links={len(links)}'}

def enrich(rows, token='', limit=50):
    from engine import fetch
    from concurrent.futures import ThreadPoolExecutor
    def one(row):
        try:
            page,url=fetch(row['Submission URL']); row.update(score(page,url,row))
        except Exception as e:
            row.update({'Site quality':None,'Page readiness':None,'Risk indicators':None,'Score evidence':'Page unavailable: '+str(e)[:180]})
        return row
    with ThreadPoolExecutor(max_workers=5) as pool: rows=list(pool.map(one,rows))
    return rows,f"Local analysis completed: {sum(r.get('Site quality') is not None for r in rows)}/{len(rows)} pages scored. Not Moz metrics."

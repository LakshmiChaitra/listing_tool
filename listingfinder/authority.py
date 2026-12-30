"""Attach source-attributed authority metrics to listing results."""
import csv
import io
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import requests

from listingfinder.database import connect as database_connect
from listingfinder.engine import LIVE
from listingfinder.paths import DATA, ROOT

DATABASE = ROOT / 'authority.sqlite3'
METRICS = ('DA', 'PA', 'Spam score')
PROVIDER = 'DAPA Checker (reported Moz metrics)'
MOZ = 'Moz API'
# Scores older than this are looked up again.
FRESH_DAYS = 30
# Moz answers up to 50 sites in one request, and uses one row of the plan for each.
BATCH, PAUSE_SECONDS = 50, 10
BROWSER_SCORES = 5000
SCOPES = ('Homepage', 'Listing URL')
FIELDS = ('url', 'scope', 'host', 'da', 'pa', 'spam', 'provider', 'checked', 'source')


def parts(url):
    value = str(url or '').strip()
    try:
        parsed = urlsplit(value if '://' in value else 'https://' + value)
    except ValueError:
        return None
    if parsed.scheme in ('http', 'https') and parsed.hostname and '.' in parsed.hostname and not parsed.username:
        return parsed
    return None


def page_url(url):
    parsed = parts(url)
    if parsed:
        return urlunsplit((parsed.scheme, parsed.netloc.lower(), parsed.path or '/', parsed.query, ''))
    return ''


def host_key(url):
    parsed = parts(url)
    return parsed.hostname.removeprefix('www.') if parsed else ''


def page_key(url):
    """One name for a page, because checkers often drop the scheme, "www." or the last slash."""
    parsed = parts(url)
    return host_key(url) + parsed.path.rstrip('/') + (f'?{parsed.query}' if parsed.query else '') if parsed else ''


def homepage_url(url):
    parsed = parts(url)
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), '/', '', '')) if parsed else ''


def day(value):
    """A valid date that is not in the future, or ''. One day ahead allows for time zones."""
    try:
        found = date.fromisoformat(str(value or '').strip()[:10])
    except ValueError:
        return ''
    return found.isoformat() if found <= datetime.now(timezone.utc).date() + timedelta(days=1) else ''


def oldest_fresh():
    return (datetime.now(timezone.utc) - timedelta(days=FRESH_DAYS)).date().isoformat()


def number(value):
    try:
        score = float(str(value).strip().removesuffix('%'))
    except ValueError:
        return None
    return score if 0 <= score <= 100 else None


@contextmanager
def connect():
    with database_connect(DATABASE, lock=724051) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS authority (
            url TEXT, scope TEXT, host TEXT, da DOUBLE PRECISION, pa DOUBLE PRECISION,
            spam DOUBLE PRECISION, provider TEXT, checked TEXT, source TEXT,
            PRIMARY KEY (url, scope)
        )""")
        db.execute("CREATE TABLE IF NOT EXISTS moz_usage (requested TEXT, rows INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS moz_unscored (host TEXT PRIMARY KEY, checked TEXT)")
        yield db


def record(url, scope, values, provider, checked, source=''):
    url = homepage_url(url) if scope == 'Homepage' else page_url(url)
    if not url or all(value is None for value in values):
        return None
    return (url, scope, host_key(url), *values, provider, checked, source)


def _store(db, records):
    db.executemany('''INSERT INTO authority VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(url, scope) DO UPDATE SET da=excluded.da, pa=excluded.pa, spam=excluded.spam,
            provider=excluded.provider, checked=excluded.checked, source=excluded.source
        WHERE excluded.checked >= authority.checked OR authority.checked = ''
    ''', records)


def observations():
    snapshots = json.loads((DATA / 'authority_observations.json').read_text())
    return [
        dict(zip(FIELDS, item))
        for batch in snapshots for result in batch['results']
        if (item := record(result['url'], 'Homepage',
                           tuple(number(result[key]) for key in ('da', 'pa', 'spam')),
                           batch['provider'], batch['retrieved'], batch['source']))
    ]


def best(page, home):
    """A page's own scores come first, unless they are old or have no DA and the homepage has newer ones."""
    if page and home and home['checked'][:10] > page['checked'][:10] and (page['da'] is None or page['checked'][:10] < oldest_fresh()):
        return home
    return page or home


def attach(rows, *, include_saved=True, imported=()):
    by_page, by_home = {}, {}
    saved = []
    if include_saved:
        with connect() as db:
            result = db.execute('SELECT * FROM authority ORDER BY checked')
            columns = [column[0] for column in result.description]
            saved = [dict(zip(columns, row)) for row in result]
    for item in [*observations(), *saved, *(dict(zip(FIELDS, entry)) for entry in imported)]:
        index = by_home if item['scope'] == 'Homepage' else by_page
        key = item['host'] if item['scope'] == 'Homepage' else page_key(item['url'])
        if key not in index or item['checked'] >= index[key]['checked']:
            index[key] = item
    for row in rows:
        url = row.get('Submission URL')
        item = best(by_page.get(page_key(url)), by_home.get(host_key(url)))
        if item:
            row.update(zip(METRICS, (item['da'], item['pa'], item['spam'])))
            row.update({'Metric provider': item['provider'], 'Metric date': item['checked'][:10],
                        'PA scope': item['scope'], 'PA URL': item['url'], 'Metric source': item['source']})
    return rows


def browser_scores(value):
    """Read scores a visitor's browser kept from an import, because a public site does not save them."""
    entries = []
    for item in value[:BROWSER_SCORES] if isinstance(value, list) else []:
        if not isinstance(item, dict) or item.get('scope') not in SCOPES or not isinstance(item.get('url'), str) or len(item['url']) > 2048:
            continue
        source = item.get('source')
        entry = record(item['url'], item['scope'], tuple(number(item.get(key)) for key in ('da', 'pa', 'spam')), str(item.get('provider') or 'CSV import')[:80],
                       day(item.get('checked')), source[:300] if isinstance(source, str) and source.startswith('https://') else '')
        if entry:
            entries.append(entry)
    return entries


URL_NAMES = ('submission url', 'url', 'urls', 'page url', 'website', 'website url', 'site', 'link', 'domain', 'domain name', 'homepage')
DA_NAMES = ('da', 'moz da', 'da score', 'home page da', 'domain authority', 'domain authority da', 'moz domain authority')
HOME_PA_NAMES = ('home page pa', 'home pa', 'homepage pa')
PA_NAMES = ('pa', 'moz pa', 'pa score', 'page authority', 'page authority pa', 'moz page authority')
SPAM_NAMES = ('spam score', 'spam', 'ss', 'spam score ss', 'moz spam score', 'moz spam')


def table(content):
    """Read CSV rows under simplified column names: "Spam Score (%)" and "spam_score" both become "spam score"."""
    content = content.lstrip('\ufeff')
    heading = content.split('\n', 1)[0]
    try:
        for raw in csv.DictReader(io.StringIO(content), delimiter=max(',;\t', key=heading.count)):
            yield {' '.join(re.findall('[a-z0-9]+', key.lower())): value.strip() for key, value in raw.items() if key and isinstance(value, str)}
    except csv.Error:
        raise ValueError('The file could not be read as CSV.') from None


def import_csv(content, checked_on='', *, persist=True):
    """Read scores from a DA/PA checker's CSV. Raises ValueError, and saves nothing, when the file or date is not usable."""
    entries, confirmations = [], {}
    for row in table(content):
        def first(names):
            return next((row[name] for name in names if row.get(name)), None)
        url = first(URL_NAMES)
        if not page_url(url):
            continue
        checker_csv = any(name in row for name in HOME_PA_NAMES)
        use_homepage = checker_csv or row.get('pa scope', '').lower() == 'homepage' or page_url(url) == homepage_url(url)
        values = tuple(map(number, (first(DA_NAMES), first((*HOME_PA_NAMES, *PA_NAMES)), first(SPAM_NAMES))))
        provider = first(('metric provider', 'seo metric source')) or (PROVIDER if checker_csv else 'CSV import')
        checked = day(first(('metric date', 'seo metric date')) or checked_on)
        item = record(url, 'Homepage' if use_homepage else 'Listing URL', values, provider, checked,
                      'https://padacheckers.com/' if provider == PROVIDER else '')
        if item:
            entries.append(item)
        flags = {name: row[name.lower()] == '1' for name in ('Free confirmed', 'Eligibility confirmed')
                 if name.lower() in row}
        if all(row.get(name) for name in ('trust review note', 'trust evidence url')):
            flags['Trust review note'] = row['trust review note']
            flags['Trust evidence URL'] = row['trust evidence url']
        if flags:
            confirmations[page_url(url)] = flags
            if not urlsplit(page_url(url)).path.strip('/'):
                confirmations[host_key(url)] = flags
    if not entries and not confirmations:
        raise ValueError('No scores were found. The first line needs column names: a URL or Domain column, and DA, PA or Spam Score.')
    if any(not dict(zip(FIELDS, item))['checked'] for item in entries):
        raise ValueError('Enter the date the scores were checked. It cannot be in the future.')
    if persist:
        with connect() as db:
            _store(db, entries)
    return confirmations, entries


def moz_settings():
    settings = {}
    config = ROOT / '.env'
    if config.is_file():
        for line in config.read_text().splitlines():
            key, sep, value = line.partition('=')
            if sep and key.strip() in ('MOZ_API_TOKEN', 'MOZ_MONTHLY_ROWS'):
                settings[key.strip()] = value.strip().strip('"\'')
    return os.getenv('MOZ_API_TOKEN', settings.get('MOZ_API_TOKEN', '')).strip(), os.getenv('MOZ_MONTHLY_ROWS', settings.get('MOZ_MONTHLY_ROWS', '50'))


def coverage(rows):
    scored = sum(all(number(row.get(key)) is not None for key in ('DA', 'Spam score')) for row in rows)
    return f'{scored} of {len(rows)} listings have scores.'


def lookup_sites(rows, skipped=()):
    """Homepages to look up, one for each site: those with no DA or old scores, live-verified listings first."""
    oldest, homes = oldest_fresh(), {}
    for row in sorted(rows, key=lambda row: row.get('Verification') != LIVE):
        url = row.get('Submission URL')
        if number(row.get('DA')) is None or (row.get('Metric date') or '') < oldest:
            homes.setdefault(host_key(url), homepage_url(url))
    return {host: url for host, url in homes.items() if host and host not in skipped}


def ask_moz(token, urls):
    """Return (scores by host, problem, whether Moz refused the request). The problem never repeats the token."""
    refused = {401: 'Moz rejected the token. Check MOZ_API_TOKEN.', 403: 'Moz rejected the token. Check MOZ_API_TOKEN and what your Moz plan includes.',
               429: 'Moz is limiting requests, or your Moz plan has no rows left. Check your Moz account.'}
    try:
        response = requests.post('https://api.moz.com/jsonrpc', headers={'x-moz-token': token},
            json={'jsonrpc': '2.0', 'id': str(uuid.uuid4()), 'method': 'data.site.metrics.fetch.multiple',
                  'params': {'data': {'site_queries': [{'query': url, 'scope': 'url'} for url in urls]}}},
            timeout=12)
        if response.status_code >= 400:
            problem = refused.get(response.status_code, f'Moz could not answer (HTTP {response.status_code}). Try again later.')
            return {}, problem, response.status_code < 500
        data = response.json()
    except requests.Timeout:
        return {}, 'Moz did not answer in time. Try again later.', False
    except (requests.RequestException, ValueError):
        return {}, 'Moz could not be reached. Try again later.', False
    result = data.get('result') if isinstance(data, dict) and not data.get('error') else None
    if not isinstance(result, dict):
        error = data.get('error') if isinstance(data, dict) else None
        code = error.get('status') if isinstance(error, dict) else None
        return {}, refused.get(code if isinstance(code, int) else 0, 'Moz refused the lookup. Check the access and rows left in your Moz account.'), True
    found = {}
    for answer in result.get('data', result).get('results_by_site') or []:
        query = answer.get('site_query') or {}
        host = host_key((query.get('original_site_query') or {}).get('query') or query.get('query'))
        metrics = answer.get('site_metrics') or {}
        found[host] = tuple(number(metrics.get(key)) for key in ('domain_authority', 'page_authority', 'spam_score'))
    return found, '', False


def fill(rows, *, live=False):
    """Add saved scores, and with `live` spend Moz rows on listings that have none or only old ones. Returns (rows, message)."""
    if not rows:
        return rows, ''
    attach(rows)
    if not live:
        return rows, ''
    token, cap = moz_settings()
    if not token:
        return rows, 'DA and Spam Score need a Moz token or a CSV import. ' + coverage(rows)
    try:
        cap = max(1, int(cap))
    except ValueError:
        return rows, 'Set MOZ_MONTHLY_ROWS to a positive number.'
    if not lookup_sites(rows):
        return rows, f'Every listing already has scores from the last {FRESH_DAYS} days.'
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    with connect() as db:
        if not db.postgres:
            db.execute('BEGIN IMMEDIATE')
        unscored = {row[0] for row in db.execute('SELECT host FROM moz_unscored WHERE checked>=?', (oldest_fresh(),)).fetchall()}
        sites = lookup_sites(rows, unscored)
        if not sites:
            return rows, 'Moz has no scores for the listings that are still blank. A CSV import can add them.'
        used, last = db.execute('SELECT COALESCE(SUM(rows), 0), MAX(requested) FROM moz_usage WHERE requested LIKE ?',
                                (stamp[:7] + '%',)).fetchone()
        if used >= cap:
            return rows, f'The monthly Moz limit is reached: {used} of {cap} rows used. Raise MOZ_MONTHLY_ROWS, import a CSV, or wait until next month.'
        waited = (now - datetime.fromisoformat(last)).total_seconds() if last else PAUSE_SECONDS
        if waited < PAUSE_SECONDS:
            return rows, f'A Moz lookup just ran. Wait {PAUSE_SECONDS} seconds and try again.'
        targets = dict(list(sites.items())[:min(cap - used, BATCH)])
        db.execute('INSERT INTO moz_usage VALUES (?, ?)', (stamp, len(targets)))

    found, problem, refused = ask_moz(token, list(targets.values()))
    updates = [item for host, values in found.items() if host in targets
               and (item := record(targets[host], 'Homepage', values, MOZ, stamp, 'https://moz.com/api/'))]
    with connect() as db:
        if refused:
            # A refused request returns no rows, so it does not count toward the limit.
            db.execute('UPDATE moz_usage SET rows=0 WHERE requested=?', (stamp,))
        if problem:
            return rows, problem
        _store(db, updates)
        scored = {host_key(item[0]) for item in updates}
        # Remember sites Moz does not know, so they do not use rows again next time.
        db.executemany('INSERT INTO moz_unscored VALUES (?, ?) ON CONFLICT (host) DO UPDATE SET checked=excluded.checked',
                       [(host, stamp[:10]) for host in targets if host not in scored])
    left, remaining = len(sites) - len(targets), cap - used - len(targets)
    message = f'Moz returned scores for {len(updates)} of {len(targets)} websites. {remaining} of {cap} Moz rows are left this month.'
    if left:
        message += f' {left} more {"website needs" if left == 1 else "websites need"} scores.' + (' Select Get Moz scores again.' if remaining else '')
    return attach(rows), message

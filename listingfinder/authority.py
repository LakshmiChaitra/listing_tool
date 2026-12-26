"""Attach source-attributed authority metrics to listing results."""
import csv
import io
import json
import os
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import requests

from listingfinder.database import connect as database_connect
from listingfinder.paths import DATA, ROOT

DATABASE = ROOT / 'authority.sqlite3'
METRICS = ('DA', 'PA', 'Spam score')
PROVIDER = 'DAPA Checker (reported Moz metrics)'
MOZ = 'Moz API'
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


def homepage_url(url):
    parsed = parts(url)
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), '/', '', '')) if parsed else ''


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
        key = item['host'] if item['scope'] == 'Homepage' else item['url']
        if key not in index or item['checked'] >= index[key]['checked']:
            index[key] = item
    for row in rows:
        url = page_url(row.get('Submission URL'))
        item = by_page.get(url) or by_home.get(host_key(url))
        if item:
            row.update(zip(METRICS, (item['da'], item['pa'], item['spam'])))
            row.update({'Metric provider': item['provider'], 'Metric date': item['checked'][:10],
                        'PA scope': item['scope'], 'PA URL': item['url'], 'Metric source': item['source']})
    return rows


def import_csv(content, checked_on='', *, persist=True):
    entries, confirmations = [], {}
    for raw in csv.DictReader(io.StringIO(content.lstrip('\ufeff'))):
        row = {key.strip().lower(): value for key, value in raw.items() if key}
        url = row.get('submission url') or row.get('url') or row.get('website') or row.get('domain')
        if not page_url(url):
            continue
        checker_csv = 'home page pa' in row or 'home pa' in row
        use_homepage = (checker_csv or str(row.get('pa scope')).strip().lower() == 'homepage'
                        or page_url(url) == homepage_url(url))
        pa = row.get('home page pa') or row.get('home pa') or row.get('pa')
        values = tuple(map(number, (row.get('da') or row.get('moz da'), pa,
                                    row.get('spam score') or row.get('spam score (%)') or
                                    row.get('spam score %') or row.get('spam') or row.get('ss'))))
        provider = row.get('metric provider') or (PROVIDER if checker_csv else 'CSV import')
        checked = (row.get('metric date') or checked_on).strip()
        try:
            checked = date.fromisoformat(checked).isoformat()
        except ValueError:
            checked = ''
        item = record(url, 'Homepage' if use_homepage else 'Listing URL', values, provider, checked,
                      'https://padacheckers.com/' if provider == PROVIDER else '')
        if item:
            entries.append(item)
        flags = {name: row[name.lower()] == '1' for name in ('Free confirmed', 'Eligibility confirmed')
                 if name.lower() in row}
        if all(row.get(name) for name in ('trust review note', 'trust evidence url')):
            flags['Trust review note'] = row['trust review note'].strip()
            flags['Trust evidence URL'] = row['trust evidence url'].strip()
        if flags:
            confirmations[page_url(url)] = flags
            if not urlsplit(page_url(url)).path.strip('/'):
                confirmations[host_key(url)] = flags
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


def fill(rows, *, live=False):
    if not rows:
        return rows, ''
    attach(rows)
    if not live:
        return rows, ''
    token, cap = moz_settings()
    if not token:
        return rows, 'Saved metrics applied. Live lookups need a Moz API token.'
    try:
        cap = max(1, int(cap))
    except ValueError:
        return rows, 'Set MOZ_MONTHLY_ROWS to a positive number.'
    now = datetime.now(timezone.utc)
    fresh = (now - timedelta(days=30)).date().isoformat()
    urls = list(dict.fromkeys(page_url(row.get('Submission URL')) for row in rows
                              if row.get('Metric provider') != MOZ or row.get('Metric date', '') < fresh))
    urls = [url for url in urls if url]
    if not urls:
        return rows, 'Recent Moz metrics are already loaded.'
    stamp = now.isoformat()
    with connect() as db:
        if not db.postgres:
            db.execute('BEGIN IMMEDIATE')
        used, last = db.execute('SELECT COALESCE(SUM(rows), 0), MAX(requested) FROM moz_usage WHERE requested LIKE ?',
                                (stamp[:7] + '%',)).fetchone()
        if used >= cap:
            return rows, 'The monthly Moz lookup limit has been reached.'
        if last and (now - datetime.fromisoformat(last)).total_seconds() < 10:
            return rows, 'Moz lookup was just used. Wait 10 seconds before retrying.'
        targets = urls[:min(cap - used, 50)]
        db.execute('INSERT INTO moz_usage VALUES (?, ?)', (stamp, len(targets)))

    try:
        response = requests.post('https://api.moz.com/jsonrpc', headers={'x-moz-token': token},
            json={'jsonrpc': '2.0', 'id': str(uuid.uuid4()), 'method': 'data.site.metrics.fetch.multiple',
                  'params': {'data': {'site_queries': [{'query': url, 'scope': 'url'} for url in targets]}}},
            timeout=12)
        response.raise_for_status()
        data = response.json()
        if data.get('error') or not isinstance(data.get('result'), dict):
            return rows, 'Moz could not return metrics. Check API access and quota.'
    except (requests.RequestException, ValueError):
        return rows, 'Moz lookup failed. Saved metrics are still shown.'

    result = data['result'].get('data', data['result'])
    updates = []
    for answer in result.get('results_by_site', []):
        query = answer.get('site_query', {})
        url = page_url((query.get('original_site_query') or {}).get('query') or query.get('query'))
        if url not in targets:
            continue
        metrics = answer.get('site_metrics', {})
        item = record(url, 'Listing URL', tuple(number(metrics.get(key)) for key in
                      ('domain_authority', 'page_authority', 'spam_score')), MOZ, stamp,
                      'https://moz.com/api/')
        if item:
            updates.append(item)
    with connect() as db:
        _store(db, updates)
    return attach(rows), f'Moz returned scores for {len(updates)} of {len(targets)} requested URLs.'

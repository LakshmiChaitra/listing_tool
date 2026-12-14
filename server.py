import io
import json
import os
import re
from secrets import compare_digest
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime
from itertools import zip_longest
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import pandas as pd
from ddgs import DDGS
from ddgs.exceptions import DDGSException
from flask import Flask, Response, g, request, jsonify, send_file, stream_with_context
from requests import RequestException
from authority import attach, fill, homepage_url, host_key, import_csv, moz_settings, page_url
from database import connect as database_connect
from engine import (ACTION_PATH, BASE, BUSINESS_LISTING, CATS, CITIES, CITY_REGIONS,
                    GLOBAL_SUBMISSION_TYPES, SUBMISSION_TYPES, UAE, UAE_CITY_REGIONS,
                    domain, fetch, reviewed_rows, text, verify)
from upgrade import authority_sort_key, classify, quality
from backlinks import UNKNOWN, inspect_backlink, listing_fields
from pricing import MAX_LINKS, MAX_PAGE_LINKS, antops_free_options, check_price, discover_links
from existing_import import MAX_IMPORT_BYTES, import_hosts, import_links
from ai_discovery import ai_listing_urls, ai_search_enabled
from regional_search import (directory_roundups, directory_search_hit, local_directory_queries,
                             provider_locale, roundup_links)
from openpyxl.styles import Font, PatternFill
from threading import BoundedSemaphore
app=Flask(__name__)
HOSTED = os.getenv('LISTINGFINDER_HOSTED') == '1' or os.getenv('RENDER') == 'true'
PUBLIC = HOSTED and os.getenv('LISTINGFINDER_PUBLIC') == '1'
BROWSER_HISTORY = HOSTED and (PUBLIC or not os.getenv('DATABASE_URL'))
PASSWORD = os.getenv('LISTINGFINDER_PASSWORD', '').encode()
if HOSTED and not PUBLIC and not PASSWORD:
    raise RuntimeError('Hosted ListingFinder requires LISTINGFINDER_PASSWORD.')
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024
public_network_slots = BoundedSemaphore(2)
public_search_pool = ThreadPoolExecutor(max_workers=8)
public_page_pool = ThreadPoolExecutor(max_workers=10)
EXPORT_HISTORY = BASE / 'report_history.sqlite3'
COUNTRIES = json.loads((BASE / 'locations.json').read_text(encoding='utf-8'))
US_STATES = json.loads((BASE / 'us_states.json').read_text(encoding='utf-8'))
LOCATIONS = {*COUNTRIES, 'Global', *(f'{state}, USA' for state in US_STATES)} | CITY_REGIONS


def listing_key(url):
    normalized = page_url(url)
    if not normalized:
        return ''
    parsed = urlsplit(normalized)
    query = [
        (name, value) for name, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not name.lower().startswith('utm_') and name.lower() not in ('gclid', 'fbclid', 'msclkid')
    ]
    return urlunsplit(('https', parsed.netloc.removeprefix('www.'),
                       parsed.path.rstrip('/') or '/', urlencode(sorted(query)), ''))


@contextmanager
def listing_history():
    with database_connect(EXPORT_HISTORY, lock=724052) as db:
        db.execute('CREATE TABLE IF NOT EXISTS exported_listings (url TEXT PRIMARY KEY)')
        yield db


def download_status(rows):
    if BROWSER_HISTORY:
        return [False] * len(rows)
    with listing_history() as db:
        return [
            db.execute('SELECT 1 FROM exported_listings WHERE url=?', (listing_key(row['Submission URL']),)).fetchone()
            is not None
            for row in rows
        ]


def remember_discovery(site, industry, regions, found, excluded):
    with listing_history() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS discovered_listings (
            site TEXT, industry TEXT, region TEXT, url TEXT, listing TEXT,
            PRIMARY KEY (site, industry, region, url)
        )''')
        db.executemany('''INSERT INTO discovered_listings VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (site, industry, region, url) DO UPDATE SET listing=excluded.listing''', (
            (site, industry, row['Search region'], url, json.dumps(row))
            for url, row in found.items()
        ))
        saved = list(db.execute(
            f"SELECT url, listing FROM discovered_listings WHERE site=? AND industry=? AND region IN ({','.join('?' for _ in regions)}) ORDER BY url",
            (site, industry, *regions),
        ))
    for url, listing in saved:
        if url in found:
            continue
        row = json.loads(listing)
        if row['Website'] not in excluded:
            found[url] = dict(row, previously_found=True)


@app.get('/')
def home(): return send_file(BASE/'index.html')

@app.get('/browser-history.js')
def browser_history_script():
    return send_file(BASE / 'browser_history.js')


@app.before_request
def require_password():
    if not HOSTED or PUBLIC or request.endpoint == 'health':
        return None
    credentials = request.authorization
    if credentials and credentials.type == 'basic' and credentials.username == 'listingfinder':
        if compare_digest((credentials.password or '').encode(), PASSWORD):
            return None
    return 'Sign in to ListingFinder.', 401, {'WWW-Authenticate': 'Basic realm="ListingFinder", charset="UTF-8"',
                                             'Cache-Control': 'no-store'}


@app.before_request
def reserve_public_network_slot():
    if PUBLIC and request.endpoint in ('search', 'backlink_type', 'check_pricing', 'pricing_page_links',
                                       'existing_site_import'):
        if not public_network_slots.acquire(blocking=False):
            return jsonify(error='ListingFinder is busy. Try again in a moment.'), 503, {'Retry-After': '15'}
        g.public_network_slot = True


@app.teardown_request
def release_public_network_slot(error):
    if g.pop('public_network_slot', False):
        public_network_slots.release()


@app.get('/healthz')
def health():
    return 'ok'


@app.get('/locations')
def locations():
    response = jsonify(COUNTRIES)
    response.headers['X-ListingFinder-Browser-History'] = '1' if BROWSER_HISTORY else '0'
    return response


@app.get('/us-states')
def us_states():
    return jsonify(US_STATES)


@app.get('/cities')
def cities():
    return jsonify({'USA': CITIES['USA'], 'UAE': list(CITIES[UAE])})


@app.get('/submission-types')
def submission_types():
    return jsonify(list(SUBMISSION_TYPES))


def website_domains(hosts):
    if not isinstance(hosts, list) or len(hosts) > 5000:
        raise ValueError('Add up to 5,000 website addresses at a time.')
    domains = set()
    for host in hosts:
        if isinstance(host, str) and len(host) <= 253 and re.fullmatch(r'[a-zA-Z0-9.-]+', host):
            root = domain(host.rstrip('.'))
            if '.' in root:
                domains.add(root.lower())
    return domains


@app.post('/existing-sites')
def existing_sites():
    payload = request.get_json(silent=True)
    try:
        return jsonify(domains=sorted(website_domains(payload.get('hosts') if isinstance(payload, dict) else None)))
    except ValueError as error:
        return jsonify(error=str(error)), 400


@app.post('/existing-site-import')
@app.post('/pricing-file-links', defaults={'for_pricing': True})
def existing_site_import(for_pricing=False):
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        return jsonify(error='Choose an Excel (.xlsx) or PDF (.pdf) file.'), 400
    try:
        data = upload.stream.read(MAX_IMPORT_BYTES + 1)
        if for_pricing:
            return jsonify(import_links(upload.filename, data, MAX_PAGE_LINKS))
        return jsonify(hosts=import_hosts(upload.filename, data))
    except ValueError as error:
        return jsonify(error=str(error)), 400


def public_results(pool, action, items, timeout):
    futures = [pool.submit(action, item) for item in items]
    finished, pending = wait(futures, timeout=timeout)
    for future in pending:
        future.cancel()
    return [future.result() for future in futures if future in finished], len(pending)

def search_query(task, backend='duckduckgo,brave,startpage', locale=None, *, page=1):
    query, region, category, submission_type = task
    try:
        hits = DDGS(timeout=5).text(query, max_results=16, backend=backend, page=page,
                                  region=locale or provider_locale(region, query))
    except DDGSException as error:
        return [], str(error) != 'No results found.'
    except Exception:
        return [], True
    relevant = (hit for hit in hits
                if submission_type != BUSINESS_LISTING or directory_search_hit(hit))
    return [(hit.get('href', ''), region, category, submission_type) for hit in relevant], False


def search_market(region):
    if region in CITY_REGIONS:
        city, qualifier = region.split(', ', 1)
        area = qualifier.replace('USA', 'United States') if region.endswith(', USA') else 'UAE'
        return f'"{city}" {area}'
    if region.endswith(', USA'):
        return f'"{region.removesuffix(", USA")}" United States'
    return {'USA': 'United States', UAE: 'UAE'}.get(region, region)


def business_queries(region, niche):
    market = 'worldwide' if region == 'Global' else search_market(region)
    queries = [f'{market} business directory add your company',
               f'{market} business directory free listing submit company',
               f'{market} {niche if niche != "General Business" else "local"} directory claim or submit business',
               f'{market} company directory free profile create business account',
               f'{market} free yellow pages add your business register listing']
    if region == UAE or region in UAE_CITY_REGIONS:
        city = region.split(', ', 1)[0]
        arabic_city = CITIES[UAE][city][0] if city in CITIES[UAE] else ''
        queries.insert(1, f'دليل الشركات الإمارات {arabic_city} أضف شركتك مجانا إدراج شركة')
    return list(dict.fromkeys([*queries, *local_directory_queries(region, market)]))


def search_candidates(search_results, excluded, reviewed, business):
    candidates, duplicates = {}, set()
    known_pages = {listing_key(row['Submission URL']) for row in reviewed}
    # Take a result from each query before considering the next result from any query.
    for batch in zip_longest(*(hits for hits, _ in search_results)):
        for hit in batch:
            if hit is None:
                continue
            link, region, category, kind = hit
            if not isinstance(link, str) or not link.startswith(('https://', 'http://')):
                continue
            page = listing_key(link)
            if not page or page in known_pages:
                continue
            key = domain(link)
            if key in excluded:
                duplicates.add(key)
                continue
            if key:
                candidates.setdefault((page, region), hit)
    ordered = list(candidates.values())
    if business:
        ordered.sort(key=lambda hit: not ACTION_PATH.search(urlsplit(hit[0]).path))
    return ordered, duplicates



def preview_rows(rows):
    return [
        dict(listing_fields(row), listing_key=listing_key(row['Submission URL']), downloaded=downloaded,
             **{'Review status': classify(row)})
        for row, downloaded in zip(rows, download_status(rows))
    ]


def check_candidate(candidate):
    try:
        return candidate, verify(candidate)
    except (RequestException, ValueError):
        return candidate, None


def discovery_events(tasks, excluded, reviewed_options, paid_rows, submission_type,
                     site, regions, selected_industry, industry, notice):
    search_results = []
    failed_queries = 0
    yield {'stage': 'searching', 'completed': 0, 'total': len(tasks)}
    for offset in range(0, len(tasks), 8):
        batch = tasks[offset:offset + 8]
        results, _ = public_results(public_search_pool, lambda task: (task, search_query(task)), batch, timeout=15)
        by_query = dict(results)
        retry = [task for task in batch if not by_query.get(task, ([], True))[0]]
        if retry:
            yield {'stage': 'retrying', 'completed': 0, 'total': len(retry)}
            retried, _ = public_results(
                public_search_pool, lambda task: (task, search_query(task, backend='yahoo,mojeek,startpage', locale='wt-wt')),
                retry, timeout=16,
            )
            by_query.update(retried)
        for task in batch:
            hits, failed = by_query.get(task, ([], True))
            search_results.append((hits, failed))
            failed_queries += failed
        yield {'stage': 'searching', 'completed': offset + len(batch), 'total': len(tasks)}

    total_queries = len(tasks)
    roundup_sources = {}
    roundup_publishers = set()
    known_sites = {row['Website'] for row in reviewed_options}
    if submission_type == BUSINESS_LISTING:
        # Check another results page for the strongest queries in larger markets.
        deeper = []
        for region in regions:
            if region not in ('India', 'Global'):
                continue
            queries = [(task, len(hits)) for task, (hits, _) in zip(tasks, search_results)
                       if task[1] == region and hits]
            deeper.extend(task for task, _ in sorted(queries, key=lambda item: -item[1])[:2])
        if deeper:
            yield {'stage': 'deeper', 'completed': 0, 'total': len(deeper)}
            results, timed_out = public_results(
                public_search_pool, lambda task: search_query(task, page=2), deeper, timeout=15,
            )
            search_results.extend(results)
            failed_queries += timed_out + sum(failed for _, failed in results)
            total_queries += len(deeper)
        initial, _ = search_candidates(search_results, excluded, reviewed_options, True)
        sites_by_region = {region: set() for region in regions}
        for url, region, _, _ in initial:
            sites_by_region[region].add(domain(url))
        followup = [
            (f'{search_market(region)} list of local business directories and citation sites', region, industry, submission_type)
            for region, sites in sites_by_region.items() if len(sites) < 8
        ]
        if followup:
            yield {'stage': 'deeper', 'completed': 0, 'total': len(followup)}
            results, timed_out = public_results(public_search_pool, search_query, followup, timeout=15)
            search_results.extend(results)
            failed_queries += timed_out + sum(failed for _, failed in results)
            total_queries += len(followup)
            initial, _ = search_candidates(search_results, excluded, reviewed_options, True)
        roundup_sources = directory_roundups(regions, initial)
        if roundup_sources:
            yield {'stage': 'roundups', 'completed': 0, 'total': len(roundup_sources)}
            links, _ = public_results(
                public_page_pool, lambda source: (source, roundup_links(source[0], excluded | known_sites,
                                                                          heading=source[1])),
                roundup_sources, timeout=18,
            )
            for roundup, urls in links:
                roundup_publishers.update(domain(url) for url in urls)
                for region in roundup_sources[roundup]:
                    search_results.append(([(url, region, industry, submission_type) for url in urls], False))

    if ai_search_enabled():
        for round_index in range(2):
            yield {'stage': 'ai', 'completed': round_index, 'total': 2}
            try:
                suggestions = ai_listing_urls(regions, industry, submission_type,
                                              deeper=bool(round_index), known_sites=known_sites)
            except (RequestException, ValueError):
                notice = ' '.join(filter(None, (notice, 'An AI search pass was unavailable.')))
                break
            known_sites.update(domain(url) for url in suggestions)
            search_results.append(([(url, region, industry, submission_type)
                                    for region in regions for url in suggestions], False))

    candidates, duplicates = search_candidates(search_results, excluded, reviewed_options,
                                               submission_type == BUSINESS_LISTING)
    guide_urls = {url for url, _ in roundup_sources}
    candidates = [item for item in candidates if item[0] not in guide_urls]
    unchecked = 0
    rows = {}
    checked_pages = []
    yield {'stage': 'checking', 'completed': 0, 'total': len(candidates)}
    for offset in range(0, len(candidates), 10):
        batch = candidates[offset:offset + 10]
        found, timed_out = public_results(public_page_pool, check_candidate, batch, timeout=20)
        unchecked += timed_out
        verified = dict(found)
        additions = []
        for candidate in batch:
            link, region, _, _ = candidate
            row = verified.get(candidate)
            if candidate not in verified:
                outcome = 'Check timed out'
            elif not row:
                outcome = 'Free submission unconfirmed'
            elif row['Website'] in excluded:
                outcome = 'Excluded domain'
                duplicates.add(row['Website'])
            else:
                outcome = 'Free submission found'
                key = listing_key(row['Submission URL'])
                if key not in rows:
                    rows[key] = row
                    additions.append(row)
            checked_pages.append({'Page URL': link, 'Search region': region, 'Outcome': outcome})
        update = {'stage': 'checking', 'completed': offset + len(batch), 'total': len(candidates)}
        if additions:
            update['rows'] = preview_rows(attach(additions, include_saved=not PUBLIC))
        yield update

    live_matches = len(rows)
    if not BROWSER_HISTORY:
        remember_discovery(site, f'locations-v2:{selected_industry}:{submission_type}', regions, rows, excluded)
    discovered_count = len(rows)
    for row in reviewed_options:
        key = listing_key(row['Submission URL'])
        if submission_type == BUSINESS_LISTING:
            rows[key] = row
        else:
            rows.setdefault(key, row)
    reviewed = len(rows) - discovered_count
    if PUBLIC:
        results, authority_notice = attach(list(rows.values()), include_saved=False), ''
    else:
        results, authority_notice = fill(list(rows.values()), live=bool(moz_settings()[0]))
    yield dict(stage='complete', category=industry, rows=preview_rows(results), paid_rows=paid_rows,
               checked=len(checked_pages), checked_pages=checked_pages, unchecked=unchecked, deferred=0,
               duplicates=len(duplicates), failed_queries=failed_queries, total_queries=total_queries,
               reviewed=reviewed, web_candidates=len(candidates), live_matches=live_matches,
               roundup_publishers=len(roundup_publishers), notice=notice,
               authority_notice=authority_notice, browser_history=BROWSER_HISTORY)


def stream_discovery(events):
    for event in events:
        yield json.dumps(event, separators=(',', ':')) + '\n'


@app.post('/search-preview', endpoint='search_preview')
@app.post('/search')
def search():
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or not isinstance(data.get('url'), str):
            raise ValueError('Enter a website URL.')
        website = data['url'].strip()
        url = website if '://' in website else 'https://' + website
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or '.' not in parsed.hostname:
            raise ValueError('Enter a valid website URL.')
        regions = data.get('regions')
        if not isinstance(regions, list) or not regions or any(
            not isinstance(region, str) or region not in LOCATIONS for region in regions
        ):
            raise ValueError('Select at least one valid location.')
        regions = list(dict.fromkeys(regions))
        broader = {region.split(', ', 1)[1] for region in regions if region in CITY_REGIONS}
        if any(region.endswith(', USA') for region in regions):
            broader.add('USA')
        regions = [region for region in regions if region not in broader]
        if PUBLIC and len(regions) > 6:
            raise ValueError('Choose up to six locations per search.')
        industry = data.get('industry', 'Auto')
        if industry not in (*CATS, 'Auto', 'General Business'):
            raise ValueError('Select a valid industry.')
        selected_industry = industry
        submission_type = data.get('submission_type', '')
        if not isinstance(submission_type, str) or (submission_type and submission_type not in SUBMISSION_TYPES):
            raise ValueError('Select a valid submission type.')
        submission_type = submission_type or BUSINESS_LISTING
        site = host_key(url)
        preview_only = request.endpoint == 'search_preview'
        wants_stream = not preview_only and request.args.get('stream') == '1'
        body, final, notice = '', url, ''
        if industry == 'Auto':
            if site == 'grammarworkout.com':
                body = 'education language learning grammar'
            elif site == 'fashionrerun.com':
                # The public site describes its retail stores but can block automated homepage requests.
                body = 'retail clothing shop store products'
            elif not preview_only:
                try:
                    if PUBLIC:
                        pages, _ = public_results(public_page_pool, fetch, [url], timeout=4)
                        if not pages:
                            raise RequestException('Homepage took too long.')
                        page, final = pages[0]
                    else:
                        page, final = fetch(url)
                    body = text(page).lower()
                except RequestException:
                    notice = 'Homepage unavailable. Searching General Business. Select an industry for more relevant results.'
            scores = {key: sum(body.count(word) for word in words) for key, words in CATS.items()}
            industry = max(scores, key=scores.get) if any(scores.values()) else 'General Business'

        excluded = {domain(url), domain(final)}
        excluded.update(domain(link) for link in re.findall(r'(?:https?://)?(?:[\w-]+\.)+[a-zA-Z]{2,}', str(data.get('exclude', ''))))
        excluded.update(website_domains(data.get('existing_sites', [])))
        catalog_industry = None if preview_only and selected_industry == 'Auto' and not body else industry
        reviewed_options = reviewed_rows(catalog_industry, regions, excluded, submission_type)
        paid_rows = reviewed_rows(catalog_industry, regions, excluded, submission_type, paid=True)
        if paid_rows:
            attach(paid_rows, include_saved=not PUBLIC)
        if preview_only:
            return jsonify(rows=preview_rows(attach(reviewed_options, include_saved=not PUBLIC)), paid_rows=paid_rows)

        regional_tasks = []
        niche = 'language learning' if industry == 'Education' and (site == 'grammarworkout.com' or 'language' in body) else industry
        for region in regions:
            if submission_type == BUSINESS_LISTING:
                queries = business_queries(region, niche)
            else:
                market = '' if region == 'Global' else search_market(region)
                topic = '' if niche == 'General Business' else niche
                terms = SUBMISSION_TYPES[submission_type].split('|')
                queries = [' '.join(filter(None, (market, topic, terms[0], 'free'))),
                           ' '.join(filter(None, (market, topic, terms[-1], terms[1]))),
                           ' '.join(filter(None, (market, terms[1], 'free submission guidelines')))]
            regional_tasks.append([(query, region, industry, submission_type) for query in queries])
        if submission_type in GLOBAL_SUBMISSION_TYPES and 'Global' not in regions:
            term = SUBMISSION_TYPES[submission_type].split('|')[0]
            query = ' '.join(filter(None, ('' if niche == 'General Business' else niche, term, 'free')))
            regional_tasks.append([(query, 'Global', industry, submission_type)])
        tasks = [task for group in zip_longest(*regional_tasks) for task in group if task is not None]

        events = discovery_events(tasks, excluded, reviewed_options, paid_rows, submission_type,
                                  site, regions, selected_industry, industry, notice)
        if wants_stream:
            return Response(stream_with_context(stream_discovery(events)), mimetype='application/x-ndjson',
                            headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        for result in events:
            if result.pop('stage') == 'complete':
                return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
@app.get('/antops-free-options')
def antops_free_list():
    return jsonify(antops_free_options())


@app.post('/pricing-page-links')
def pricing_page_links():
    payload = request.get_json(silent=True)
    url = payload.get('url') if isinstance(payload, dict) else None
    if not isinstance(url, str) or not 0 < len(url.strip()) <= 2048:
        return jsonify(error='Enter the URL of the public page with links.'), 400
    heading = payload.get('section', '')
    if not isinstance(heading, str) or len(heading) > 120:
        return jsonify(error='The table section must be 120 characters or fewer.'), 400
    try:
        results, _ = public_results(public_page_pool, lambda page: discover_links(page, heading.strip()),
                                    [url], timeout=12)
        if results:
            return jsonify(results[0])
        return jsonify(error='The page took too long to read.'), 504
    except ValueError:
        return jsonify(error='Enter a valid public HTTP or HTTPS address.'), 400
    except RequestException:
        return jsonify(error='The public page could not be opened.'), 422


@app.post('/check-pricing')
def check_pricing():
    payload = request.get_json(silent=True)
    links = payload.get('links') if isinstance(payload, dict) else None
    if not isinstance(links, list) or not 1 <= len(links) <= MAX_LINKS or any(
        not isinstance(link, str) or not 0 < len(link.strip()) <= 2048 for link in links
    ):
        return jsonify(error=f'Provide 1 to {MAX_LINKS} valid links, one per line.'), 400

    unique = list(dict.fromkeys(link.strip() for link in links))
    tasks = [public_page_pool.submit(check_price, link) for link in unique]
    finished, _ = wait(tasks, timeout=16)
    rows = []
    for link, task in zip(unique, tasks):
        if task in finished:
            rows.append(task.result())
        else:
            task.cancel()
            rows.append({'input': link, 'status': 'Unknown', 'evidence': [],
                         'message': 'The publisher took too long to respond.'})
    return jsonify(rows=rows)


@app.post('/backlink-type')
def backlink_type():
    data = request.get_json(silent=True)
    keys = ('submission_url', 'published_url', 'website')
    if not isinstance(data, dict) or any(
        not isinstance(data.get(key), str) or not 0 < len(data[key].strip()) <= 2048 for key in keys
    ):
        return jsonify(error='Enter the public URL of the published listing.'), 400

    urls = tuple(data[key].strip() for key in keys)
    try:
        if PUBLIC:
            results, _ = public_results(public_page_pool, lambda urls: inspect_backlink(*urls), [urls], timeout=12)
            kind, message = results[0] if results else (UNKNOWN, 'The published listing page took too long to inspect.')
        else:
            kind, message = inspect_backlink(*urls)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    return jsonify({'Link type': kind, 'message': message})


@app.post('/authority')
def authority():
    if PUBLIC:
        return jsonify(rows=request.json['rows'], message='For new scores, import a bulk checker CSV.')
    rows, message = fill(request.json['rows'], live=True)
    for row in rows:
        row['Review status'] = classify(row)
    return jsonify(rows=rows, message=message)


@app.post('/report-status')
def report_status():
    return jsonify(downloaded=download_status(request.json['rows']))


def excel_report(allrows):
    allrows = [{key: value for key, value in listing_fields(row).items()
                if key not in ('downloaded', 'previously_found', 'listing_key')}
               for row in allrows]
    allrows.sort(key=authority_sort_key)
    rows = [row for row in allrows if classify(row) == 'Verified']
    out = io.BytesIO()
    with pd.ExcelWriter(out,engine='openpyxl') as w:
        today = datetime.now(ZoneInfo('Asia/Kolkata')).date().isoformat()
        pd.DataFrame([{
            'Date': today, 'URL': homepage_url(r['Submission URL']),
            'Submission Type': r.get('Submission Type', ''), 'Submission URL': r['Submission URL'],
            'DA': r.get('DA'), 'PA': r.get('PA'), 'SS': r.get('Spam score'),
            'Submission Status': 'Not submitted',
            'Remarks': ' · '.join(str(value) for value in [
                quality(r), r.get('Category'), 'Homepage PA' if r.get('PA scope') == 'Homepage' else '',
                r.get('Trust review note'), r.get('Trust evidence URL')
            ] if value),
            'Link type': r['Link type'],
        } for r in allrows]).to_excel(w,index=False,sheet_name='Sheet1')
        pd.DataFrame([{'URL':r['Submission URL'],'Domain Authority (DA)':r.get('DA'),'Page Authority (PA)':r.get('PA'),'Spam Score (%)':r.get('Spam score'),'Link type':r['Link type']} for r in allrows]).to_excel(w,index=False,sheet_name='Sheet2')
        pd.DataFrame([{
            'URL': r['Submission URL'], 'Domain Authority (DA)': r.get('DA'),
            'Page Authority (PA)': r.get('PA'), 'PA scope': r.get('PA scope'), 'PA URL': r.get('PA URL'),
            'Spam Score (%)': r.get('Spam score'), 'Metric provider': r.get('Metric provider'),
            'Metric date': r.get('Metric date'), 'Metric source': r.get('Metric source'),
            'Review status': classify(r),
            'Submission Type': r.get('Submission Type'), 'SEO quality': quality(r),
            'Link type': r['Link type'],
        } for r in allrows]).to_excel(w, index=False, sheet_name='Authority metrics')
        pd.DataFrame(rows).to_excel(w,index=False,sheet_name='Verification')
        pd.DataFrame([r for r in allrows if classify(r)=='Pending']).to_excel(w,index=False,sheet_name='Pending')
        pd.DataFrame([r for r in allrows if classify(r)=='Rejected']).to_excel(w,index=False,sheet_name='Rejected')
        for ws in w.sheets.values():
            ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
            for c in ws[1]: c.fill=PatternFill('solid',fgColor='17263E'); c.font=Font(color='FFFFFF',bold=True)
            for col in ws.columns:
                for cell in col:
                    if cell.data_type == 'f':
                        cell.data_type = 's'
                ws.column_dimensions[col[0].column_letter].width=min(65,max(18,max(len(str(c.value or '')) for c in col)+2))
    out.seek(0)
    return out


def send_report(rows, skipped=0):
    response = send_file(excel_report(rows), as_attachment=True, download_name='ListingFinder.xlsx')
    response.headers['X-Exported-Count'] = str(len(rows))
    response.headers['X-Skipped-Count'] = str(skipped)
    return response


@app.post('/export')
def export():
    payload = request.get_json(silent=True)
    rows = payload.get('rows') if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return jsonify(error='Provide the listings to export.'), 400

    listings = {}
    for row in rows:
        if (isinstance(row, dict) and 'Price (USD)' not in row
                and quality(row) in ('Preferred', 'Acceptable', 'Trust review')
                and (key := listing_key(row.get('Submission URL')))):
            listings.setdefault(key, row)
    if not listings:
        return jsonify(error='No listings meet the DA and Spam Score requirements.'), 400
    if BROWSER_HISTORY:
        return send_report(list(listings.values()))

    with listing_history() as history:
        if not history.postgres:
            history.execute('BEGIN IMMEDIATE')
        new_listings = {}
        for url, row in listings.items():
            if history.execute('INSERT INTO exported_listings VALUES (?) ON CONFLICT (url) DO NOTHING', (url,)).rowcount:
                new_listings[url] = row
        if not new_listings:
            return jsonify(error='No new listings to export. All current listings were already included in a report.'), 409
        response = send_report(list(new_listings.values()), skipped=len(listings) - len(new_listings))
    return response


@app.post('/import')
def import_scores():
    d=request.json
    confirmations, entries = import_csv(d['csv'], d.get('checked_on', ''), persist=not PUBLIC)
    rows = attach(d['rows'], include_saved=not PUBLIC, imported=entries if PUBLIC else ())
    for row in rows:
        url = row['Submission URL']
        row.update(confirmations.get(page_url(url), confirmations.get(host_key(url), {})))
        row['Review status'] = classify(row)
    return jsonify(rows=rows, message=f'Imported scores for {len(entries)} URLs.')
if __name__=='__main__': app.run(host='127.0.0.1',port=int(os.getenv('LISTINGFINDER_PORT', '8765')))

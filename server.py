import io
import json
import os
import re
from secrets import compare_digest
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import pandas as pd
from flask import Flask, Response, g, request, jsonify, send_file, stream_with_context
from requests import RequestException
from authority import attach, fill, homepage_url, host_key, import_csv, moz_settings, page_url
from database import connect as database_connect
from discovery import DiscoveryRun, RunStore
from engine import (BASE, BUSINESS_LISTING, CATS, CITIES, CITY_REGIONS, SUBMISSION_TYPES, UAE,
                    domain, fetch, reviewed_rows, text)
from upgrade import authority_sort_key, classify, quality
from backlinks import UNKNOWN, inspect_backlink, listing_fields
from pricing import MAX_LINKS, MAX_PAGE_LINKS, antops_free_options, check_price, discover_links
from existing_import import MAX_IMPORT_BYTES, import_hosts, import_links
from settings import TARGETS, load_env_file
from openpyxl.styles import Font, PatternFill
from threading import BoundedSemaphore
load_env_file()
app=Flask(__name__)
HOSTED = os.getenv('LISTINGFINDER_HOSTED') == '1' or os.getenv('RENDER') == 'true'
PUBLIC = HOSTED and os.getenv('LISTINGFINDER_PUBLIC') == '1'
BROWSER_HISTORY = HOSTED and (PUBLIC or not os.getenv('DATABASE_URL'))
PASSWORD = os.getenv('LISTINGFINDER_PASSWORD', '').encode()
if HOSTED and not PUBLIC and not PASSWORD:
    raise RuntimeError('Hosted ListingFinder requires LISTINGFINDER_PASSWORD.')
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024
public_network_slots = BoundedSemaphore(2)
# Searches run for minutes, so they have their own slots and leave the link checker available.
public_search_slots = BoundedSemaphore(2)
public_search_pool = ThreadPoolExecutor(max_workers=8)
public_page_pool = ThreadPoolExecutor(max_workers=16)
runs = RunStore()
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


def saved_discoveries(db, site, industry, regions):
    db.execute('''CREATE TABLE IF NOT EXISTS discovered_listings (
        site TEXT, industry TEXT, region TEXT, url TEXT, listing TEXT,
        PRIMARY KEY (site, industry, region, url)
    )''')
    return [(url, json.loads(listing)) for url, listing in db.execute(
        f"SELECT url, listing FROM discovered_listings WHERE site=? AND industry=? AND region IN ({','.join('?' for _ in regions)}) ORDER BY url",
        (site, industry, *regions),
    )]


def earlier_discoveries(site, industry, regions):
    with listing_history() as db:
        return saved_discoveries(db, site, industry, regions)


def remember_discovery(site, industry, regions, found, excluded, listed=()):
    with listing_history() as db:
        saved = saved_discoveries(db, site, industry, regions)
        db.executemany('''INSERT INTO discovered_listings VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (site, industry, region, url) DO UPDATE SET listing=excluded.listing''', (
            (site, industry, row['Search region'], url, json.dumps(row))
            for url, row in found.items()
        ))
    for url, row in saved:
        if url not in found and row['Website'] not in excluded and row['Website'] not in listed:
            found[url] = dict(row, previously_found=True, Verification='Found in an earlier search')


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
        slots = public_search_slots if request.endpoint == 'search' else public_network_slots
        if not slots.acquire(blocking=False):
            return jsonify(error='ListingFinder is busy. Try again in a moment.'), 503, {'Retry-After': '15'}
        g.public_network_slot = slots


@app.teardown_request
def release_public_network_slot(error):
    if slots := g.pop('public_network_slot', None):
        slots.release()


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

def preview_rows(rows):
    return [
        dict(listing_fields(row), listing_key=listing_key(row['Submission URL']), downloaded=downloaded,
             **{'Review status': classify(row)})
        for row, downloaded in zip(rows, download_status(rows))
    ]


def known_links(value, regions):
    """Accept links the browser saved from earlier searches so this run can check them again."""
    if not isinstance(value, list):
        return []
    links = []
    for item in value[:200]:
        if (isinstance(item, dict) and isinstance(item.get('url'), str) and len(item['url']) <= 2048
                and item.get('region') in regions and page_url(item['url'])):
            links.append({'url': item['url'], 'region': item['region']})
    return links


def discovery_events(run):
    """Run or continue a search. The caller holds run.lock."""
    try:
        for update in run.execute(public_search_pool, public_page_pool):
            if 'rows' in update:
                update['rows'] = preview_rows(attach(update['rows'], include_saved=not PUBLIC))
            yield update
        yield completed_search(run)
    finally:
        run.lock.release()


def completed_search(run):
    details = run.context
    rows = {listing_key(row['Submission URL']): row for row in run.rows()}
    live = {key: row for key, row in rows.items() if row['Verification'] == 'Live check'
            and not row['Status'].startswith('Publisher review')}
    reviewed = len(rows) - len(live)
    if not BROWSER_HISTORY:
        listed = {row['Website'] for row in rows.values()} if run.business else set()
        earlier = dict(live)
        remember_discovery(details['site'], details['history'], run.accepted_regions, earlier, run.excluded, listed)
        for key, row in earlier.items():
            rows.setdefault(key, row)
    if PUBLIC:
        results, authority_notice = attach(list(rows.values()), include_saved=False), ''
    else:
        results, authority_notice = fill(list(rows.values()), live=bool(moz_settings()[0]))
    checked_pages = list(run.checked.values())
    return dict(
        run.progress('complete'), category=run.industry, rows=preview_rows(results), paid_rows=details['paid_rows'],
        pending_rows=run.pending_rows(), checked=len(checked_pages), checked_pages=checked_pages,
        unchecked=sum(page['Outcome'] == 'Check timed out' for page in checked_pages), deferred=len(run.queue),
        duplicates=len(run.duplicates), failed_queries=run.failed_searches, total_queries=run.searches,
        reviewed=reviewed, web_candidates=run.web_candidates, live_matches=len(live),
        roundup_publishers=len(run.roundup_publishers), notice=' '.join(filter(None, (details['notice'], run.notices()))),
        authority_notice=authority_notice, browser_history=BROWSER_HISTORY,
        stop_reason=run.stop_reason, message=run.message(), can_continue=run.can_continue(), elapsed=run.elapsed,
        providers={name: dict(statuses) for name, statuses in run.provider_status.items()})


def respond_with_run(run, wants_stream):
    if not run.lock.acquire(blocking=False):
        return jsonify(error='This search is still running.'), 409
    events = discovery_events(run)
    if wants_stream:
        # Start the generator now so its cleanup always runs, even if the browser leaves at once.
        first = next(events)

        def stream():
            try:
                yield from stream_discovery([first])
                yield from stream_discovery(events)
            finally:
                events.close()
        response = Response(stream_with_context(stream()), mimetype='application/x-ndjson',
                            headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})
        response.call_on_close(events.close)
        return response
    for event in events:
        if event.pop('stage') == 'complete':
            return jsonify(event)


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
        wants_stream = request.endpoint != 'search_preview' and request.args.get('stream') == '1'
        target = data.get('target', TARGETS[0])
        if isinstance(target, bool) or target not in TARGETS:
            raise ValueError('Choose a target of 50 or 100 listings.')
        if data.get('continue_run') and request.endpoint != 'search_preview':
            run = runs.get(data['continue_run'])
            if run is None:
                return jsonify(error='This search has expired. Start it again to look for more.', expired=True), 410
            if run.lock.locked():
                return jsonify(error='This search is still running.'), 409
            run.exclude(website_domains(data.get('existing_sites', [])))
            run.extend()
            return respond_with_run(run, wants_stream)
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

        niche = 'language learning' if industry == 'Education' and (site == 'grammarworkout.com' or 'language' in body) else industry
        history = f'locations-v2:{selected_industry}:{submission_type}'
        known = known_links(data.get('known'), (*regions, 'Global'))
        if not BROWSER_HISTORY:
            known += [{'url': row['Submission URL'], 'region': row['Search region']}
                      for _, row in earlier_discoveries(site, history, regions)]
        run = DiscoveryRun(
            regions=regions, submission_type=submission_type, industry=industry, niche=niche, excluded=excluded,
            reviewed=attach(reviewed_options, include_saved=not PUBLIC), target=target, listing_key=listing_key, known=known,
            context={'site': site, 'history': history, 'paid_rows': paid_rows, 'notice': notice})
        runs.add(run)
        return respond_with_run(run, wants_stream)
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


# Shown in the app only. The workbook keeps its existing columns.
DISCOVERY_FIELDS = ('Verification', 'Checked on', 'Pricing status', 'Locations served', 'Submission route', 'Match reason')


def excel_report(allrows):
    allrows = [{key: value for key, value in listing_fields(row).items()
                if key not in ('downloaded', 'previously_found', 'listing_key', *DISCOVERY_FIELDS)}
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

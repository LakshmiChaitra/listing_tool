import io
import json
import logging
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
from listingfinder.authority import BROWSER_SCORES, FIELDS, attach, browser_scores, fill, homepage_url, host_key, import_csv, moz_settings, page_url
from listingfinder.database import connect as database_connect
from listingfinder import knowledge
from listingfinder import storage
from listingfinder import usage
from listingfinder.brief import GENERAL, PRICES, TERMS, Brief, phrases
from listingfinder.business_profile import analyze
from listingfinder.categories import CATEGORIES, COMPETITORS, BACKLINKS
from listingfinder.credentials import (RETIRED, SEARCH, TOKEN_HEADER, TestLimit, carries_keys, new_token, owner_keys_allowed, read_keys,
                                       token_matches)
from listingfinder.discovery import DiscoveryRun
from listingfinder.engine import (BUSINESS_LISTING, CATS, CITIES, CITY_REGIONS, LIVE, PRICE_INVITATION, PRICE_MEMBERSHIP, PRICE_PAID,
                    SUBMISSION_TYPES, UAE, domain, fetch, reviewed_rows, text)
from listingfinder.exports import VIEWS, complete_report, csv_file, select, view_file
from listingfinder.jobs import PRIVATE_PAUSE_SECONDS, PUBLIC_PAUSE_SECONDS, UNWATCHED_SECONDS, Job, JobStore, where
from listingfinder.search_provider import DENIED, EMPTY, KEYED, OK, QUOTA, RATE_LIMITED, TIMEOUT, keyed_providers
from listingfinder.upgrade import authority_sort_key, classify, quality
from listingfinder.backlinks import UNKNOWN, inspect_backlink, listing_fields
from listingfinder.paths import DATA, ROOT, WEB
from listingfinder.pricing import MAX_LINKS, MAX_PAGE_LINKS, antops_free_options, check_price, discover_links
from listingfinder.existing_import import MAX_IMPORT_BYTES, import_hosts, import_links
from listingfinder.settings import (CUSTOM_RANGES, LEGACY_TARGETS, MODES, Limits, load_env_file, positive, price_per_request, research_limits,
                      server_caps)
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font, PatternFill
from threading import BoundedSemaphore
load_env_file()
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
for noisy in ('ddgs', 'primp', 'httpx', 'urllib3'):
    logging.getLogger(noisy).setLevel(logging.WARNING)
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
public_page_pool = ThreadPoolExecutor(max_workers=16)
test_limit = TestLimit()
# The page has no inline scripts or styles, so injected markup cannot run and read the keys a visitor saved.
CONTENT_POLICY = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; form-action 'self'; "
                  "base-uri 'none'; frame-ancestors 'none'")
EXPORT_HISTORY = ROOT / 'report_history.sqlite3'
COUNTRIES = json.loads((DATA / 'locations.json').read_text(encoding='utf-8'))
US_STATES = json.loads((DATA / 'us_states.json').read_text(encoding='utf-8'))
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


jobs = JobStore(listing_key)


@contextmanager
def listing_history():
    with database_connect(EXPORT_HISTORY, lock=724052) as db:
        db.execute('CREATE TABLE IF NOT EXISTS exported_listings (url TEXT PRIMARY KEY)')
        yield db


def download_status(rows):
    if BROWSER_HISTORY or not rows:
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


@app.get('/')
def home(): return send_file(WEB / 'index.html')

@app.get('/browser-history.js')
def browser_history_script():
    return send_file(WEB / 'browser_history.js')


@app.get('/research.js')
def research_script():
    return send_file(WEB / 'research.js')


@app.get('/research.css')
def research_styles():
    return send_file(WEB / 'research.css')


@app.after_request
def protect_response(response):
    response.headers['Content-Security-Policy'] = CONTENT_POLICY
    response.headers['X-Content-Type-Options'] = 'nosniff'
    if carries_keys(request):
        response.headers['Cache-Control'] = 'no-store'
    return response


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
    if PUBLIC and request.endpoint in ('analyze_site', 'backlink_type', 'check_pricing', 'pricing_page_links',
                                       'existing_site_import', 'api_test'):
        slots = public_network_slots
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
    return jsonify({'USA': CITIES['USA'], 'UAE': list(CITIES[UAE]), 'India': TERMS['states']['India']})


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


def known_place(region):
    """Accept "City, Country" or "City, State, Country" for countries without a built-in city list."""
    parts = region.split(', ') if isinstance(region, str) and len(region) <= 120 else []
    return (2 <= len(parts) <= 3 and parts[-1] in COUNTRIES
            and all(re.fullmatch(r"[^\W\d_][\w .'’-]{1,59}", part) for part in parts[:-1]))


def completed_search(run):
    """Build the final result, and remember what this run learned about each directory."""
    details = run.context
    if PUBLIC:
        results, authority_notice = attach(run.rows(), include_saved=False), ''
    else:
        # A visitor's own run never spends any of the owner's keys by itself, and that includes Moz.
        results, authority_notice = fill(run.rows(), live=bool(moz_settings()[0]) and not run.user_keys)
    live = [row for row in results if row['Verification'] == LIVE]
    checks = [(row['Website'], row['Verification'], row.get('Reason') or '') for row in (*live, *run.others.values())]
    try:
        knowledge.remember(live, run.brief.submission_type, checks)
    except Exception as error:  # The results still matter when the local database cannot be written.
        logging.getLogger('listingfinder').warning('event=knowledge-failed kind=%s', type(error).__name__)
    checked_pages = list(run.checked.values())[-3000:]
    return dict(
        run.progress('complete'), category=', '.join(run.brief.industries), rows=preview_rows(results), paid_rows=details.get('paid_rows', []),
        pending_rows=run.pending_rows(), rejected_rows=run.rejected_rows()[:2000], checked=len(checked_pages), checked_pages=checked_pages,
        unchecked=sum(page['Outcome'] == 'Check timed out' for page in checked_pages), deferred=len(run.queue),
        duplicates=len(run.duplicates), failed_queries=run.failed_searches, total_queries=run.searches,
        web_candidates=run.web_candidates, live_matches=len(live), roundup_publishers=len(run.roundup_publishers),
        notice=' '.join(filter(None, (details.get('notice'), run.notices()))), authority_notice=authority_notice,
        browser_history=BROWSER_HISTORY, message=run.message(), can_continue=run.can_continue(),
        providers={name: dict(statuses) for name, statuses in run.provider_status.items()},
        statistics=run.statistics(), queries=[dict(stats, query=query) for query, stats in run.query_stats.items()],
        presence=run.presence, mentions=list(run.mentions.values()), brief=run.brief.as_dict(), limits=run.limits.as_dict(),
        research_category=run.category.label, site=details.get('site', ''))


class Refused(Exception):
    """This visitor may not continue this run. Carries the answer to send."""


def allow_control(run):
    """Only the browser that started a run with its own keys may change it. Knowing the run ID is not enough."""
    if run.user_keys and not token_matches(request.headers.get(TOKEN_HEADER, ''), run.control_hash):
        raise Refused(jsonify(error='Only the browser that started this research can change it. You can still view and export it, '
                                    'or start new research.', view_only=True), 403)


def allow_more(run, credentials):
    """A run that used a visitor's keys needs them again, so it never carries on with the owner's."""
    if run.user_keys == RETIRED:
        raise Refused(jsonify(error='This earlier research can be viewed and exported, but not continued. Start new research to find more.'), 400)
    allow_control(run)
    if run.user_keys and not credentials.kind:
        raise Refused(jsonify(error='This research used your own Serper key. Add the key again under Search API to find more.', needs_key=True), 400)


def take_keys(run, credentials):
    """Give a run the visitor's keys. Returns the control token when the run needs a new one, to send once."""
    if not credentials.kind:
        return ''
    token = ''
    if not run.control_hash:
        token, run.control_hash = new_token()
    run.pause_limit = PUBLIC_PAUSE_SECONDS if PUBLIC else PRIVATE_PAUSE_SECONDS
    run.use_keys(credentials)
    return token


def start_job(job, prepare=None):
    """Start or continue a job. Returns an error response when it cannot run."""
    release = None
    if PUBLIC:
        if not public_search_slots.acquire(blocking=False):
            return jsonify(error='ListingFinder is busy. Try again in a moment.'), 503, {'Retry-After': '15'}
        release = public_search_slots.release
    started = False
    try:
        started = job.start(completed_search, release=release, unwatched=UNWATCHED_SECONDS if PUBLIC else 0, prepare=prepare)
    except Refused as refusal:
        return refusal.args
    finally:
        if release and not started:
            release()
    if not started:
        return jsonify(error='This search is still running.'), 409
    return None


def with_scores(update):
    """Add the latest saved scores. A finished run may be opened long after its result was saved."""
    if update.get('rows') and not (PUBLIC and update['stage'] == 'complete'):
        update = dict(update, rows=preview_rows(attach([dict(row) for row in update['rows']], include_saved=not PUBLIC)))
    return update


def stream_job(job, watching=True):
    if not job.active and job.final is None:
        job.final = completed_search(job.run)

    def lines():
        events = job.events(watching)
        try:
            for event in events:
                yield json.dumps(with_scores(event), separators=(',', ':')) + '\n'
        finally:
            events.close()
    return Response(stream_with_context(lines()), mimetype='application/x-ndjson',
                    headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


def respond_with_job(job, wants_stream, credentials, change=None):
    token = ''

    def prepare():
        nonlocal token
        if change:
            change()
        token = take_keys(job.run, credentials)
    if problem := start_job(job, prepare):
        return problem
    if wants_stream:
        response = stream_job(job)
    else:
        result = job.result()
        if result is None:
            response = jsonify(error=job.failed)
            response.status_code = 500
        else:
            response = jsonify({key: value for key, value in result.items() if key != 'stage'})
    if token:
        response.headers[TOKEN_HEADER] = token
    return response


def requested_limits(data, own_search=False):
    """Read the research mode, or the earlier 50 and 100 targets. `own_search` means the visitor pays for the searches."""
    mode = data.get('mode')
    if mode is None:
        target = data.get('target', 50)
        if isinstance(target, bool) or target not in LEGACY_TARGETS:
            raise ValueError('Choose a target of 50 or 100 listings.')
        mode = LEGACY_TARGETS[target]
    limits = research_limits(mode, data.get('custom'))
    if PUBLIC:
        # Visitors share the owner's key, so one visitor cannot spend a large budget. Their own credits are theirs to spend.
        cap = limits.requests if own_search else positive('LISTINGFINDER_PUBLIC_RUN_REQUESTS', 100, 1000)
        limits = Limits(limits.target, min(limits.requests, cap), min(limits.pages, 1200), min(limits.seconds, 1200),
                        limits.depth, min(limits.workers, 12), limits.cost)
    return limits


def requested_regions(data):
    regions = data.get('regions')
    if not isinstance(regions, list) or not regions or len(regions) > 40 or any(
        not isinstance(region, str) or region not in LOCATIONS and not known_place(region) for region in regions
    ):
        raise ValueError('Select at least one valid location.')
    regions = list(dict.fromkeys(regions))
    broader = {region.split(', ', 1)[1] for region in regions if ', ' in region}
    broader |= {region.rsplit(', ', 1)[1] for region in regions if ', ' in region}
    regions = [region for region in regions if region not in broader]
    if PUBLIC and len(regions) > 6:
        raise ValueError('Choose up to six locations per search.')
    return regions


def requested_competitors(value):
    """Read competitor names and websites, one per line."""
    found = []
    lines = value.splitlines() if isinstance(value, str) else value if isinstance(value, list) else []
    for line in lines[:10]:
        if not isinstance(line, str) or not line.strip():
            continue
        address = re.search(r'(?:https?://)?((?:[\w-]+\.)+[a-z]{2,})\S*', line, re.I)
        site = domain(address.group(1)).lower() if address else ''
        name = ' '.join(phrases([line.replace(address.group(), ' ') if address else line], 1)).strip(' ,|–—-')
        if name or site:
            found.append({'name': name or site.split('.')[0].replace('-', ' ').title(), 'domain': site})
    return found


def detect_industry(url, site, preview_only):
    """Guess an industry from the homepage. Returns (industry, final URL, page text, notice)."""
    body, final, notice = '', url, ''
    if site == 'grammarworkout.com':
        body = 'education language learning grammar'
    elif site == 'fashionrerun.com':
        # The public site describes its retail stores but can block automated homepage requests.
        body = 'retail clothing shop store products'
    elif not preview_only:
        try:
            if PUBLIC:
                pages, _ = public_results(public_page_pool, fetch, [url], timeout=6)
                if not pages:
                    raise RequestException('Homepage took too long.')
                page, final = pages[0]
            else:
                page, final = fetch(url)
            body = text(page).lower()
        except RequestException:
            notice = 'Homepage unavailable. Searching General Business. Select an industry for more relevant results.'
    scores = {key: sum(body.count(word) for word in words) for key, words in CATS.items()}
    return (max(scores, key=scores.get) if any(scores.values()) else GENERAL), final, body, notice


@app.post('/search-preview', endpoint='search_preview')
@app.post('/search')
def search():
    try:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError('Enter a website URL, or an industry and location.')
        preview_only = request.endpoint == 'search_preview'
        wants_stream = not preview_only and request.args.get('stream') == '1'
        credentials = read_keys(request, HOSTED) if not preview_only else None
        if data.get('continue_run') and not preview_only:
            job = jobs.get(data['continue_run'])
            if job is None:
                return jsonify(error='This search has expired. Start it again to look for more.', expired=True), 410
            if job.active:
                return jsonify(error='This search is still running.'), 409
            limits = requested_limits(data, credentials.kind == SEARCH) if 'mode' in data or 'target' in data else None
            existing = website_domains(data.get('existing_sites', []))

            def change():
                run = job.run
                allow_more(run, credentials)
                run.limits = limits or server_caps(run.limits)
                run.step = limits.target if limits else run.step
                run.exclude(existing)
                run.extend()
            return respond_with_job(job, wants_stream, credentials, change)
        limits = requested_limits(data, bool(credentials) and credentials.kind == SEARCH)
        website = data.get('url', '')
        if not isinstance(website, str):
            raise ValueError('Enter a valid website URL.')
        website, url = website.strip(), ''
        if website:
            url = website if '://' in website else 'https://' + website
            parsed = urlsplit(url)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or '.' not in parsed.hostname:
                raise ValueError('Enter a valid website URL.')
        regions = requested_regions(data)
        industries = data.get('industries') or [data.get('industry', 'Auto')]
        if not isinstance(industries, list) or any(name not in (*CATS, 'Auto', GENERAL) for name in industries):
            raise ValueError('Select a valid industry.')
        selected_industry = industries[0]
        submission_type = data.get('submission_type', '')
        if not isinstance(submission_type, str) or (submission_type and submission_type not in SUBMISSION_TYPES):
            raise ValueError('Select a valid submission type.')
        category = data.get('research_category') or ('guest' if submission_type == 'Guest Posting' else 'general')
        if category not in CATEGORIES:
            raise ValueError('Select a valid research category.')
        if data.get('research_category') and category != 'general':
            submission_type = CATEGORIES[category].submission_type
        submission_type = submission_type or BUSINESS_LISTING
        pricing = data.get('pricing', 'any')
        if pricing not in PRICES:
            raise ValueError('Choose free, paid or any pricing.')
        competitors = requested_competitors(data.get('competitors'))
        if category in (COMPETITORS, BACKLINKS) and not competitors:
            raise ValueError('Add at least one competitor name or website for this research.')
        sub_industry = ' '.join(phrases([data.get('sub_industry') or ''], 1))
        products, keywords = phrases(data.get('products')), phrases(data.get('keywords'))
        if not website and selected_industry == 'Auto' and not (sub_industry or products or keywords or competitors):
            raise ValueError('Enter a website URL, or choose an industry or keywords.')
        site = host_key(url) if url else ''
        body, final, notice = '', url, ''
        if 'Auto' in industries:
            detected = GENERAL
            if url:
                detected, final, body, notice = detect_industry(url, site, preview_only)
            industries = [detected if name == 'Auto' else name for name in industries]
        assumed = CATEGORIES[category].industry
        if assumed and industries == [GENERAL]:
            industries = [assumed]
        industries = [name for name in dict.fromkeys(industries) if name != GENERAL or len(set(industries)) == 1]
        excluded = {domain(address) for address in (url, final) if address}
        excluded.update(domain(link) for link in re.findall(r'(?:https?://)?(?:[\w-]+\.)+[a-zA-Z]{2,}', str(data.get('exclude', ''))))
        excluded.update(website_domains(data.get('existing_sites', [])))
        if site == 'grammarworkout.com' and industries == ['Education'] and not keywords:
            keywords = ['language learning']
        brief = Brief(regions=regions, submission_type=submission_type, category=category, industries=industries,
                      business_name=' '.join(phrases([data.get('business_name') or ''], 1)), sub_industry=sub_industry, products=products,
                      keywords=keywords, competitors=competitors, audience=data.get('audience') if data.get('audience') in ('B2B', 'B2C') else '',
                      pricing=pricing, languages=[] if data.get('local_languages', True) else ['en'])
        catalog_industry = None if preview_only and selected_industry == 'Auto' and not body else brief.industry
        reviewed_options, paid_rows = [], []
        if category in ('general', 'guest', 'citations'):
            if pricing != 'paid':
                reviewed_options = reviewed_rows(catalog_industry, regions, excluded, submission_type)
            paid_rows = reviewed_rows(catalog_industry, regions, excluded, submission_type, paid=True)
            attach(paid_rows, include_saved=not PUBLIC)
        if preview_only:
            return jsonify(rows=preview_rows(attach(reviewed_options, include_saved=not PUBLIC)), paid_rows=paid_rows)

        known = known_links(data.get('known'), (*regions, 'Global'))
        if category not in (BACKLINKS,):
            known += knowledge.relevant(brief, excluded)
        if not BROWSER_HISTORY and site:
            history = f'locations-v2:{selected_industry}:{submission_type}'
            known += [{'url': row['Submission URL'], 'region': row['Search region']} for _, row in earlier_discoveries(site, history, regions)]
        run = DiscoveryRun(brief, excluded=excluded, reviewed=attach(reviewed_options, include_saved=not PUBLIC), limits=limits,
                           listing_key=listing_key, known=known, providers=[] if credentials.kind else None,
                           context={'site': site, 'domain': domain(url) if url else '', 'paid_rows': paid_rows, 'notice': notice})
        title = ' · '.join(filter(None, (site or brief.business_name or ', '.join(industries), CATEGORIES[category].label if submission_type == BUSINESS_LISTING
                                         else submission_type, ', '.join(regions[:3]))))
        return respond_with_job(jobs.add(Job(run, title)), wants_stream, credentials)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400


@app.get('/runs')
def recent_runs():
    # Run titles can name a client, so a public site never lists them.
    return jsonify(runs=[] if PUBLIC else jobs.recent())


@app.get('/runs/<run_id>/stream')
def follow_run(run_id):
    job = jobs.get(run_id)
    if job is None:
        return jsonify(error='This research is no longer saved.', expired=True), 410
    # Someone who only knows the run ID may look, but does not keep the run going on the visitor's credits.
    run = job.run
    return stream_job(job, not run.user_keys or token_matches(request.headers.get(TOKEN_HEADER, ''), run.control_hash))


@app.post('/runs/<run_id>/control')
def control_run(run_id):
    data = request.get_json(silent=True)
    action = data.get('action') if isinstance(data, dict) else None
    if action not in ('pause', 'resume', 'stop'):
        return jsonify(error='Choose pause, resume or stop.'), 400
    job = jobs.get(run_id)
    if job is None:
        return jsonify(error='This research is no longer saved.'), 410
    if not job.active:
        return jsonify(error='This research is not running.'), 409
    try:
        allow_control(job.run)
    except Refused as refusal:
        return refusal.args
    return jsonify(state=job.control(action))


@app.post('/runs/<run_id>/report')
def research_report(run_id):
    """Export any view of a run. Listings appear whether or not they have SEO metrics."""
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    view, kind = data.get('view', 'complete'), data.get('format', 'xlsx')
    if view != 'complete' and view not in VIEWS or kind not in ('xlsx', 'csv') or view == 'complete' and kind == 'csv':
        return jsonify(error='Choose a valid report.'), 400
    job = jobs.get(run_id)
    if job is None:
        return jsonify(error='This research is no longer saved.'), 410
    if job.active:
        return jsonify(error='Wait for the research to finish, or stop it, before exporting.'), 409
    if job.final is None:
        job.final = completed_search(job.run)
    research = dict(job.final)
    notes = data.get('notes') if isinstance(data.get('notes'), dict) else {}
    hidden = {site for site in data.get('hidden', []) if isinstance(site, str)} if isinstance(data.get('hidden'), list) else set()
    imported = browser_scores(data.get('scores')) if PUBLIC else ()
    for name in ('rows', 'pending_rows', 'rejected_rows'):
        # A public site saves no imported scores, so the browser sends the ones it kept.
        saved = research[name] if name == 'rejected_rows' else attach([dict(row) for row in research[name]], include_saved=not PUBLIC, imported=imported)
        research[name] = [dict(row, Note=str(notes.get(row['Website'], ''))[:1000]) for row in saved if row['Website'] not in hidden]
    if view == 'complete':
        file, count = complete_report(research), len(research['rows'])
    else:
        rows = select(view, research)
        if view == 'selected':
            chosen = {site for site in data.get('selected', []) if isinstance(site, str)} if isinstance(data.get('selected'), list) else set()
            rows = [row for row in rows if row['Website'] in chosen]
        if not rows:
            return jsonify(error='There are no listings in this view to export.'), 400
        file, count = (csv_file if kind == 'csv' else view_file)(view, rows), len(rows)
    response = send_file(file, as_attachment=True, download_name=f'ListingFinder-{view}.{kind}')
    response.headers['X-Exported-Count'] = str(count)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.post('/analyze')
def analyze_site():
    data = request.get_json(silent=True)
    url = data.get('url') if isinstance(data, dict) else None
    if not isinstance(url, str) or not 0 < len(url.strip()) <= 2048:
        return jsonify(error='Enter a website URL.'), 400
    url = url.strip() if '://' in url else 'https://' + url.strip()
    url = page_url(url) or url
    try:
        results, _ = public_results(public_page_pool, analyze, [url], timeout=40)
    except (RequestException, ValueError):
        return jsonify(error='The website could not be read. Enter the details yourself.'), 422
    if not results:
        return jsonify(error='The website took too long to read. Enter the details yourself.'), 504
    found = results[0]
    found['regions'] = [country for country in found.pop('countries') if country in COUNTRIES]
    return jsonify(found)


@app.get('/research-options')
def research_options():
    """Everything the search form needs, without any key."""
    provider = next(iter(keyed_providers()), None)
    options = {'modes': {}, 'custom': CUSTOM_RANGES, 'provider': provider.name if provider else '',
               'price_per_1000': round(price_per_request(provider.name) * 1000, 4) if provider else 0, 'public': PUBLIC,
               'moz': bool(moz_settings()[0]) and not PUBLIC, 'require_user_key': not owner_keys_allowed(), 'own_modes': {}, 'most': {},
               'categories': [{'id': name, 'label': item.label, 'note': item.note, 'type': item.submission_type} for name, item in CATEGORIES.items()],
               'industries': [GENERAL, *CATS], 'views': VIEWS}
    for name in MODES:
        options['modes'][name] = requested_limits({'mode': name}).as_dict()
        options['own_modes'][name] = requested_limits({'mode': name}, own_search=True).as_dict()
    # What custom limits are reduced to, with the site's key and with the visitor's own.
    largest = {'mode': 'custom', 'custom': {name: high for name, (_, high) in CUSTOM_RANGES.items()}}
    options['most'] = {'site': requested_limits(largest).as_dict(), 'own': requested_limits(largest, own_search=True).as_dict()}
    return jsonify(options)


@app.get('/api-status')
def api_status():
    """Say which search keys are set, and what has been used. Never returns a key."""
    ready = {provider.name for provider in keyed_providers()}
    listed = [{'name': build.name, 'setting': setting, 'configured': build.name in ready, 'price_per_1000': round(price_per_request(build.name) * 1000, 4)}
              for build, setting in KEYED]
    status = {'configured': bool(ready), 'moz': bool(moz_settings()[0]), 'public': PUBLIC, 'require_user_key': not owner_keys_allowed(), 'providers': listed}
    if not PUBLIC:
        for item in listed:
            item.update(usage.summary(item['name']))
        status.update(known=knowledge.summary(), database_ok=storage.integrity())
    return jsonify(status)


def check_visitor_key(credentials):
    """Test the visitor's Serper key."""
    if not test_limit.allow(credentials.serper):
        return jsonify(ok=False, status='', message='Too many connection tests. Wait a minute and try again.'), 429, {'Retry-After': '60'}
    provider = keyed_providers(credentials)[0]
    result, billed, balance = '', 0, None
    try:
        # A changing word keeps an earlier saved result from making a bad key look valid. One retry at most.
        tries = iter((True, True))
        page = provider.search(f'business directory {datetime.now().strftime("%A %H %M %S %f")}', 'Global', permit=lambda: next(tries, False))
        result, billed = page.status, page.billed
        if result in (OK, EMPTY):
            balance = provider.balance()
    except Exception as error:  # The error text could contain the key.
        logging.getLogger('listingfinder').warning('event=key-test-failed kind=%s at=%s', type(error).__name__, where(error))
    message = {OK: 'Serper accepted your key.', EMPTY: 'Serper accepted your key.', DENIED: 'Serper rejected your key. Check that it was copied in full.',
               QUOTA: 'Your Serper account is out of credits.', RATE_LIMITED: 'Serper is limiting requests. Try again shortly.',
               TIMEOUT: 'Serper did not answer in time. Try again.'}.get(result, 'Serper could not be reached. Try again.')
    status = {OK: 'working', EMPTY: 'working', DENIED: 'rejected', QUOTA: 'empty'}.get(result, '')
    return jsonify(ok=status == 'working', status=status, message=message, credits=billed, balance=balance)


@app.post('/api-test')
def api_test():
    """Send one real request, so the user can confirm that the key works."""
    try:
        credentials = read_keys(request, HOSTED)
    except ValueError as error:
        return jsonify(ok=False, status='', error=str(error), message=str(error)), 400
    if credentials.kind:
        return check_visitor_key(credentials)
    if PUBLIC or not owner_keys_allowed():
        return jsonify(error='Add your own key to test a connection.'), 403
    wanted = (request.get_json(silent=True) or {}).get('provider')
    provider = next((item for item in keyed_providers() if not wanted or item.name == wanted), None)
    if not provider:
        return jsonify(ok=False, message='No key is set for this provider. Add LISTINGFINDER_SERPER_API_KEY to .env and restart.')
    # A changing word keeps the test from being answered by an earlier saved result.
    page = provider.search(f'business directory {datetime.now().strftime("%A %H %M %S %f")}', 'Global')
    name = provider.name
    messages = {OK: f'{name} answered with {len(page.hits)} results. The key works.', 'empty': f'{name} accepted the key but returned no results for the test.',
                'key rejected': f'{name} rejected the key. Check that it was copied in full.',
                'quota reached': f'The credits for {name} are used up, or the limit set in this app is reached.',
                'rate limited': f'{name} is limiting requests. Try again shortly.', 'timeout': f'{name} did not answer in time. Try again.'}
    message = messages.get(page.status, f'{name} could not be reached. Try again.')
    balance = provider.balance() if page.status == OK and hasattr(provider, 'balance') else None
    if balance is not None:
        message += f' Your account has {balance:,} credits left.'
    return jsonify(ok=page.status in (OK, 'empty'), message=message, results=len(page.hits), credits=page.billed, balance=balance)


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


def score_request():
    """Read the listings of a scores request. Raises ValueError when they are missing."""
    data = request.get_json(silent=True)
    rows = data.get('rows') if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > 5000 or any(not isinstance(row, dict) or not isinstance(row.get('Submission URL'), str) for row in rows):
        raise ValueError('Send the listings that need scores.')
    return data, rows


def scored_rows(rows, **details):
    for row in rows:
        row['Review status'] = classify(row)
    return jsonify(rows=rows, **details)


@app.post('/authority')
def authority():
    """Look up Moz scores. A public site never spends the owner's Moz rows."""
    if PUBLIC:
        return jsonify(error='This site does not look up Moz scores. Import a CSV instead.'), 403
    try:
        _, rows = score_request()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    rows, message = fill(rows, live=True)
    return scored_rows(rows, message=message, moz=bool(moz_settings()[0]))


@app.post('/apply-scores')
def apply_scores():
    """Add scores the browser kept from an earlier import. Looks nothing up and saves nothing."""
    try:
        data, rows = score_request()
    except ValueError as error:
        return jsonify(error=str(error)), 400
    return scored_rows(attach(rows, include_saved=not PUBLIC, imported=browser_scores(data.get('scores'))))


@app.post('/report-status')
def report_status():
    return jsonify(downloaded=download_status(request.json['rows']))


# The strict SEO workbook keeps its original columns. The research report has the rest.
REPORT_FIELDS = {'Website', 'Submission URL', 'Category', 'Search region', 'Submission Type', 'Free evidence', 'Evidence URL', 'Status', 'DA', 'PA', 'Spam score',
                 'Metric provider', 'Metric date', 'PA scope', 'PA URL', 'Metric source', 'Trust review note', 'Trust evidence URL', 'Free confirmed',
                 'Eligibility confirmed', 'Review status', 'Link type'}
NOT_FREE = (PRICE_PAID, PRICE_MEMBERSHIP, PRICE_INVITATION)


def excel_report(allrows):
    allrows = [{key: ILLEGAL_CHARACTERS_RE.sub('', value) if isinstance(value, str) else value for key, value in listing_fields(row).items()
                if key in REPORT_FIELDS}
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
        if (isinstance(row, dict) and 'Price (USD)' not in row and row.get('Pricing status') not in NOT_FREE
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
    """Import DA, PA and Spam Score from a checker's CSV. On a public site the browser keeps them instead of the server."""
    try:
        data, rows = score_request()
        if not isinstance(data.get('csv'), str):
            raise ValueError('Choose a CSV file.')
        confirmations, entries = import_csv(data['csv'], data.get('checked_on', ''), persist=not PUBLIC)
    except ValueError as error:
        return jsonify(error=str(error)), 400
    kept = entries[-BROWSER_SCORES:] if PUBLIC else []
    rows = attach(rows, include_saved=not PUBLIC, imported=kept)
    urls = {entry[0] for entry in entries}
    matched = sum(row.get('PA URL') in urls for row in rows)
    for row in rows:
        url = row['Submission URL']
        row.update(confirmations.get(page_url(url), confirmations.get(host_key(url), {})))
    return scored_rows(rows, scores=[dict(zip(FIELDS, entry)) for entry in kept],
                       message=f'Imported scores for {len(entries)} URLs. {matched} of your listings {"uses" if matched == 1 else "use"} them.')

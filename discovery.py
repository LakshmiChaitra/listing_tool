"""Run one search: plan queries, page through productive ones, and verify publishers until the target."""
import re
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit

from requests import RequestException

from ai_discovery import ai_listing_urls, ai_search_enabled
from engine import (ACTION_PATH, BLOCKED, BUSINESS_LISTING, CITIES, CITY_REGIONS, GLOBAL_SUBMISSION_TYPES, GONE,
                    INELIGIBLE, NO_ROUTE, PAID_ONLY, SUBMISSION_TYPES, UAE, UAE_CITY_REGIONS, UNCONFIRMED,
                    UNREACHABLE, VERIFIED, assess, domain, result)
from regional_search import (NON_DIRECTORY_HOSTS, ROUNDUP_PATH, directory_roundups,
                             directory_search_hit, local_directory_queries, roundup_links)
from search_provider import FINAL, OK, EMPTY, configured_providers
from settings import run_limits

PAGE_WORKERS = 12
CHECK_TIMEOUT = 45
QUEUE_ENOUGH = 40
# Wait this long before trying a silent search engine again, up to PAUSES times per run.
PAUSE_SECONDS = 20
PAUSES = 2
PENDING = {UNCONFIRMED, BLOCKED, UNREACHABLE, GONE, 'timed out'}
OUTCOME_LABELS = {VERIFIED: 'Free submission found', PAID_ONLY: 'Paid only', UNCONFIRMED: 'Needs review',
                  NO_ROUTE: 'No submission page found', BLOCKED: 'Blocked to automated checks', GONE: 'Page not found',
                  UNREACHABLE: 'Page could not be read', INELIGIBLE: 'Not eligible', 'timed out': 'Check timed out',
                  'excluded': 'Excluded domain', 'duplicate': 'Publisher already listed'}

INDUSTRY_TERMS = {
    'Education': ('schools and courses', 'tutors and training providers', 'e-learning'),
    'Technology': ('software companies', 'SaaS and startup', 'IT services'),
    'Healthcare': ('doctors and clinics', 'medical providers', 'wellness'),
    'Finance': ('financial advisors', 'accountants', 'fintech'),
    'Real Estate': ('real estate agents', 'property companies', 'property developers'),
    'Travel': ('hotels and tour operators', 'travel agencies', 'tourism'),
    'Marketing': ('marketing agencies', 'SEO and advertising agencies', 'digital agencies'),
    'Manufacturing': ('manufacturers and suppliers', 'industrial suppliers', 'B2B exporters'),
    'Legal': ('lawyers and law firms', 'attorneys', 'legal services'),
    'Retail': ('shops and stores', 'fashion and clothing stores', 'local shopping'),
}
ROUNDUP_TITLE = re.compile(
    r'\b(?:\d{2,}\+?|top|best|list of|free|high[- ](?:da|authority))\b.{0,70}\b(?:sites|directories|websites|platforms|citations|sources)\b', re.I)
CONTENT_SIGNAL = re.compile(r'submi|contribut|write for|guest|publish|upload|post|share|add|create|directory|bookmark|wiki|classified|profile', re.I)


@dataclass
class Query:
    text: str
    region: str
    family: str
    base: float
    page: int = 1
    retried: bool = False


@dataclass
class Candidate:
    url: str
    region: str
    source: str
    base: float
    known: str = ''
    retried: bool = False


def search_market(region):
    if region in CITY_REGIONS:
        city, qualifier = region.split(', ', 1)
        area = qualifier.replace('USA', 'United States') if region.endswith(', USA') else 'UAE'
        return f'"{city}" {area}'
    if region.endswith(', USA'):
        return f'"{region.removesuffix(", USA")}" United States'
    return {'USA': 'United States', UAE: 'UAE'}.get(region, region)


def business_queries(region, industry, niche):
    """Pairs of query family and wording, strongest first."""
    worldwide = region == 'Global'
    market = 'worldwide' if worldwide else search_market(region)
    topic = niche if niche != 'General Business' else 'local'
    pairs = [('directory', f'{market} business directory add your company'),
             ('free listing', f'{market} business directory free listing submit company'),
             ('industry', f'{market} {topic} directory claim or submit business'),
             ('roundup', f'free business listing sites list {market}')]
    if region == UAE or region in UAE_CITY_REGIONS:
        city = region.split(', ', 1)[0]
        arabic_city = CITIES[UAE][city][0] if city in CITIES[UAE] else ''
        pairs.append(('local language', f'دليل الشركات الإمارات {arabic_city} أضف شركتك مجانا إدراج شركة'))
    pairs.extend(('local language', query) for query in local_directory_queries(region, market))
    pairs += [('profile', f'{market} company directory free profile create business account'),
              ('yellow pages', f'{market} free yellow pages add your business register listing'),
              ('roundup', f'{market} local citation sites business directories list')]
    for term in INDUSTRY_TERMS.get(industry, ()):
        pairs.append(('industry', f'{market} {term} directory add free listing'))
    if region in CITY_REGIONS or region.endswith(', USA'):
        country = 'UAE' if region.endswith(UAE) else 'United States'
        pairs += [('national', f'{country} business directory add your business free all cities'),
                  ('national', f'{country} {topic} directory free listing register business')]
    pairs += [('b2b', f'{market} B2B marketplace supplier free company registration'),
              ('association', f'{market} chamber of commerce member business directory submit listing'),
              ('startup', f'{market} startup small business directory submit your company free'),
              ('wording', f'"add your business" {market} free'),
              ('wording', f'"list your business" {market} free directory'),
              ('wording', f'"claim your listing" {market} business directory'),
              ('wording', f'"submit your business" {market} online directory'),
              ('roundup', f'top business directories {market} free submission')]
    return pairs


def content_queries(region, submission_type, industry, niche):
    market = '' if region == 'Global' else search_market(region)
    topic = '' if niche == 'General Business' else niche
    terms = SUBMISSION_TYPES[submission_type].split('|')
    name = submission_type.lower()

    def query(*parts):
        return ' '.join(filter(None, parts))
    pairs = [('type', query(market, topic, terms[0], 'free')),
             ('type', query(market, topic, terms[-1], terms[1])),
             ('roundup', query('free', name, 'sites list', market)),
             ('guidelines', query(market, terms[1], 'free submission guidelines')),
             ('roundup', query('top', topic, name, 'websites', market))]
    pairs += [('type', query(market, term, 'free')) for term in terms]
    for term in INDUSTRY_TERMS.get(industry, ()):
        pairs += [('industry', query(market, term, terms[0]))]
    pairs += [('wording', query(f'"{term}"', topic, market)) for term in terms]
    return pairs


def plan_queries(regions, submission_type, industry, niche):
    planned, seen = [], set()
    markets = list(regions)
    if submission_type in GLOBAL_SUBMISSION_TYPES and 'Global' not in regions:
        markets.append('Global')
    for region in markets:
        pairs = (business_queries(region, industry, niche) if submission_type == BUSINESS_LISTING
                 else content_queries(region, submission_type, industry, niche))
        for index, (family, text) in enumerate(pairs):
            text = ' '.join(text.split())
            if text.casefold() not in seen:
                seen.add(text.casefold())
                planned.append(Query(text, region, family, 10 - index * 0.5))
    return planned


class DiscoveryRun:
    """All state for one search, so Find more can carry on where it stopped."""

    def __init__(self, *, regions, submission_type, industry, niche, excluded, reviewed, target, listing_key,
                 known=(), providers=None, context=None):
        self.id = token_urlsafe(16)
        self.lock = Lock()
        self.touched = monotonic()
        self.regions, self.submission_type = list(regions), submission_type
        self.industry, self.niche = industry, niche
        self.excluded = set(excluded)
        self.listing_key = listing_key
        self.context = context or {}
        self.business = submission_type == BUSINESS_LISTING
        self.accepted_regions = tuple(regions) + (
            ('Global',) if submission_type in GLOBAL_SUBMISSION_TYPES and 'Global' not in regions else ())
        self.step = self.target = target
        self.providers = providers if providers is not None else configured_providers()
        self.paused, self.pauses = {}, defaultdict(int)
        self.disabled, self.misses, self.provider_status = {}, defaultdict(int), defaultdict(lambda: defaultdict(int))
        self.queries = plan_queries(regions, submission_type, industry, niche)
        self.queue, self.seen, self.attempts = [], set(), defaultdict(int)
        self.closed = set()
        self.verified, self.pending, self.checked = {}, {}, {}
        self.reviewed = {self.identity(row): row for row in reviewed}
        self.duplicates = set()
        self.family_new, self.family_calls = defaultdict(int), defaultdict(int)
        self.source_checked, self.source_found = defaultdict(int), defaultdict(int)
        self.roundups_seen, self.roundup_queue, self.roundup_publishers = set(), [], set()
        self.ai_passes = 0 if ai_search_enabled() else 2
        self.ai_failed = False
        self.calls = self.searches = self.failed_searches = self.pages = 0
        self.web_candidates = 0
        self.elapsed = 0.0
        self.stop_reason = ''
        for row in reviewed:
            self.enqueue(row['Submission URL'], row['Search region'], 'catalog', 20, known='catalog')
        for item in known:
            self.enqueue(item['url'], item['region'], 'earlier search', 15, known='earlier')
            # Free terms and coverage are often on the homepage, where the first search started.
            home = urlsplit(item['url'])
            self.enqueue(f'{home.scheme}://{home.netloc}/', item['region'], 'earlier search', 14, known='earlier')
        for (url, heading), served in directory_roundups(self.regions, []).items() if self.business else ():
            self.add_roundup(url, heading, served, 5)

    # Identity and intake
    def identity(self, row):
        return row['Website'] if self.business else self.listing_key(row['Submission URL'])

    def publisher_limit(self):
        # One listing per directory; other types can have a second, distinct submission page.
        return 2

    def enqueue(self, url, region, source, base, known=''):
        page = self.listing_key(url)
        if not page or page in self.seen:
            return False
        site = domain(url)
        if not site or '.' not in site:
            return False
        if site in self.excluded:
            self.duplicates.add(site)
            return False
        if self.business and site.split('.', 1)[0] in NON_DIRECTORY_HOSTS:
            return False
        fresh = self.attempts[site] == 0 and not any(domain(item.url) == site for item in self.queue)
        self.seen.add(page)
        if self.business and site in self.closed:
            return False
        if ACTION_PATH.search(urlsplit(url).path):
            base += 2
        self.queue.append(Candidate(url, region, source, base, known))
        return fresh

    def add_roundup(self, url, heading, regions, base):
        key = (self.listing_key(url), heading)
        if key not in self.roundups_seen and len(self.roundups_seen) < (24 if self.target > 50 else 14):
            self.roundups_seen.add(key)
            self.roundup_queue.append((base, url, heading, list(regions)))

    def next_candidate(self):
        while self.queue:
            def score(item):
                checked = self.source_checked[item.source]
                return item.base + (4 * self.source_found[item.source] / checked if checked >= 5 else 1)
            item = max(self.queue, key=score)
            self.queue.remove(item)
            site = domain(item.url)
            if site in self.excluded or self.attempts[site] >= self.publisher_limit() or (
                    self.business and site in self.closed):
                continue
            self.attempts[site] += 1
            return item
        return None

    # Search
    def provider(self):
        now = monotonic()
        return next((item for item in self.providers
                     if item.name not in self.disabled and self.paused.get(item.name, 0) <= now), None)

    def waiting(self):
        """A search engine is paused and there are searches left for it."""
        return bool(self.queries) and any(item.name not in self.disabled for item in self.providers)

    def next_query(self):
        if not self.queries:
            return None

        def score(query):
            calls = self.family_calls[query.family]
            return query.base + (min(5, self.family_new[query.family] / calls) if calls else 2)
        query = max(self.queries, key=score)
        self.queries.remove(query)
        return query

    def take_search(self, query, provider, page):
        self.calls += page.calls
        self.searches += 1
        self.provider_status[provider.name][page.status] += 1
        self.family_calls[query.family] += 1
        if page.status in FINAL:
            self.disabled[provider.name] = page.status
        elif page.status == OK:
            self.misses[provider.name] = 0
        else:
            self.misses[provider.name] += 1
            limit = 10 if page.status == EMPTY else 4
            if self.misses[provider.name] >= limit:
                self.misses[provider.name] = 0
                if self.pauses[provider.name] < PAUSES:
                    self.pauses[provider.name] += 1
                    self.paused[provider.name] = monotonic() + PAUSE_SECONDS
                elif self.paused.get(provider.name, 0) <= monotonic():
                    self.disabled[provider.name] = 'not responding'
        if page.status not in (OK, EMPTY):
            self.failed_searches += 1
            if self.provider() and self.provider() is not provider:
                query.page = 1
                self.queries.append(query)
            elif not query.retried and provider.name not in self.disabled:
                query.retried = True
                self.queries.append(query)
            return
        fresh = 0
        for position, hit in enumerate(page.hits):
            url, title = hit['href'], hit['title']
            path = urlsplit(url).path
            if (ROUNDUP_TITLE.search(title) and path.strip('/')) or ROUNDUP_PATH.search(path):
                self.add_roundup(url, '', [query.region], 4 - position * 0.1)
                self.seen.add(self.listing_key(url))
                fresh += 1
                continue
            relevant = directory_search_hit(hit) if self.business else CONTENT_SIGNAL.search(f'{title} {hit["body"]} {path}')
            if relevant:
                fresh += self.enqueue(url, query.region, query.family, 6 - position * 0.1)
        self.family_new[query.family] += fresh
        # A page of repeats means the engine has nothing further for this wording.
        if page.more and fresh >= 2 and query.page < provider.max_page:
            self.queries.append(Query(query.text, query.region, query.family, min(9, 4 + fresh / 2), query.page + 1))

    def take_roundup(self, regions, urls):
        for index, url in enumerate(urls):
            self.roundup_publishers.add(domain(url))
            self.enqueue(url, regions[0], 'roundup', 3 - index * 0.005)

    # Verification
    def take_check(self, candidate, checked):
        if candidate.known and checked['outcome'] == UNREACHABLE and not candidate.retried:
            # Give a known listing a second try later in the run before marking it for review.
            candidate.retried, candidate.base = True, -5
            self.attempts[domain(candidate.url)] -= 1
            self.queue.append(candidate)
            return []
        self.pages += 1
        if not candidate.known:
            self.web_candidates += 1
        self.source_checked[candidate.source] += 1
        site = domain(candidate.url)
        outcome, row = checked['outcome'], checked['row']
        landed = domain(checked['url'])
        update = []
        if landed in self.excluded:
            outcome, row = 'excluded', None
            self.duplicates.add(landed)
        if row:
            key = self.identity(row)
            if key in self.verified or (self.business and landed in self.closed):
                outcome = 'duplicate'
            else:
                saved = self.reviewed.pop(key, None)
                if saved:
                    row = dict(saved, **{name: row[name] for name in (
                        'Verification', 'Checked on', 'Pricing status', 'Match reason', 'Locations served')})
                    row['Status'] = 'Publisher review; submission page confirmed today'
                self.verified[key] = row
                self.pending.pop(site, None)
                self.closed.update((site, landed))
                self.source_found[candidate.source] += 1
                update.append(row)
        elif candidate.known == 'catalog':
            update = self.recheck_reviewed(candidate, checked)
            if outcome in (NO_ROUTE, UNCONFIRMED) and update and update[0]['Verification'] == 'Publisher review':
                outcome = 'reviewed'
        if outcome in (BLOCKED, 'excluded', INELIGIBLE, PAID_ONLY):
            self.closed.add(site)
        if outcome in PENDING and (outcome != UNREACHABLE and outcome != GONE and outcome != 'timed out'
                                   or candidate.base >= 5) and candidate.known != 'catalog':
            if site not in self.closed or outcome == BLOCKED:
                self.pending.setdefault(site, {
                    'Submission URL': checked['url'], 'Website': site, 'Search region': candidate.region,
                    'Submission Type': self.submission_type, 'Pricing status': checked['pricing'],
                    'Reason': checked['reason'], 'Evidence URL': checked['evidence'],
                    'Outcome': OUTCOME_LABELS[outcome]})
        self.checked[self.listing_key(candidate.url)] = {
            'Page URL': candidate.url, 'Search region': candidate.region,
            'Outcome': OUTCOME_LABELS.get(outcome, 'Publisher review, page reachable'),
            'Reason': '' if outcome == VERIFIED else checked['reason'], 'Pricing status': checked['pricing'],
            'Evidence URL': checked['evidence']}
        return update

    def recheck_reviewed(self, candidate, checked):
        key = next((key for key, row in self.reviewed.items() if row['Submission URL'] == candidate.url), None)
        if key is None:
            return []
        row, outcome = self.reviewed[key], checked['outcome']
        moved = domain(checked['url']) != row['Website']
        if outcome in (NO_ROUTE, UNCONFIRMED) and not moved:
            # The dated review stands; the live page just does not repeat every detail.
            del self.reviewed[key]
            row['Status'] = f"Publisher review of {row['Checked on']}; page is online"
            self.verified[key] = row
            self.closed.add(row['Website'])
            return [row]
        row['Verification'] = 'Needs review'
        row['Status'] = f"Publisher review of {row['Checked on']}. " + (
            'The page now leads to another website.' if moved else checked['reason'])
        if outcome == PAID_ONLY:
            row['Pricing status'] = checked['pricing']
        return [row]

    # Reporting
    def count(self):
        return len(self.verified)

    def pending_rows(self):
        return [row for site, row in self.pending.items() if site not in self.verified]

    def rows(self):
        return [*self.verified.values(), *self.reviewed.values()]

    def pending_total(self):
        return len(self.pending_rows()) + sum(row['Verification'] == 'Needs review' for row in self.reviewed.values())

    def can_continue(self):
        return bool(self.queue or self.roundup_queue or self.ai_passes < 2
                    or self.queries and (self.provider() or 'not responding' in self.disabled.values()))

    def progress(self, stage='checking'):
        done = self.pages + len(self.queue)
        return {'stage': stage, 'completed': self.pages, 'total': max(done, self.pages), 'run_id': self.id,
                'target': self.target, 'verified': self.count(), 'pending': self.pending_total(),
                'searches': self.searches, 'provider_calls': self.calls, 'pages_checked': self.pages}

    def exclude(self, domains):
        self.excluded.update(domains)
        self.verified = {key: row for key, row in self.verified.items() if row['Website'] not in self.excluded}
        self.reviewed = {key: row for key, row in self.reviewed.items() if row['Website'] not in self.excluded}
        self.pending = {site: row for site, row in self.pending.items() if site not in self.excluded}

    def extend(self):
        if self.count() >= self.target:
            self.target += self.step
        # Free engines often recover after a pause. Rejected keys and spent quotas do not.
        for name in [name for name, status in self.disabled.items() if status == 'not responding']:
            del self.disabled[name]
            self.misses[name] = 0
        self.pauses.clear()
        self.paused.clear()

    def message(self):
        verified = f'{self.count()} of {self.target} verified free listings found.'
        if self.stop_reason == 'target':
            verified = f'Target reached. {self.count()} verified free listings found.'
        reason = {'target': '', 'searches': 'Search budget reached.', 'pages': 'Page check budget reached.',
                  'time': 'Time limit reached.', 'exhausted': 'The available sources had no further candidates.',
                  'provider': 'Web search stopped responding. Try Find more in a few minutes.',
                  }.get(self.stop_reason, '')
        waiting = self.pending_total()
        review = f'{waiting} more {"candidate needs" if waiting == 1 else "candidates need"} review.' if waiting else ''
        return ' '.join(filter(None, (verified, reason, review)))

    def notices(self):
        notes = []
        for name, status in self.disabled.items():
            following = self.provider()
            notes.append(f'{name}: {status}.' + (f' Continued with {following.name}.' if following else ''))
        if self.ai_failed:
            notes.append('An AI search pass was unavailable.')
        return ' '.join(notes)

    def execute(self, search_pool, page_pool, *, clock=monotonic):
        """Yield progress until the target, a limit, or the end of the available sources."""
        started = clock()
        max_calls, max_pages, max_seconds = run_limits(self.step)
        first_call, first_page = self.calls, self.pages
        jobs = {}
        self.stop_reason = ''
        yield self.progress('searching')

        def running(kind):
            return sum(job[0] == kind for job in jobs.values())
        try:
            while True:
                self.touched = monotonic()
                spent, checked = self.calls - first_call, self.pages - first_page
                if self.count() >= self.target:
                    self.stop_reason = 'target'
                elif clock() - started >= max_seconds:
                    self.stop_reason = 'time'
                elif checked >= max_pages:
                    self.stop_reason = 'pages'
                if self.stop_reason:
                    break
                while self.roundup_queue and running('roundup') < 3 and len(self.queue) < QUEUE_ENOUGH:
                    job = max(self.roundup_queue, key=lambda item: item[0])
                    self.roundup_queue.remove(job)
                    _, url, heading, regions = job
                    closed = self.excluded | self.closed
                    future = page_pool.submit(roundup_links, url, closed, heading=heading)
                    jobs[future] = ('roundup', (job, regions), clock())
                provider = self.provider()
                searching = running('search')
                # Reserve the worst case, so retries inside an adapter stay within the budget.
                while (provider and self.queries and searching < provider.parallel
                       and spent + (searching + 1) * 2 <= max(2, max_calls) and len(self.queue) < QUEUE_ENOUGH):
                    query = self.next_query()
                    future = search_pool.submit(provider.search, query.text, query.region, query.page)
                    jobs[future] = ('search', (query, provider), clock())
                    searching += 1
                if (self.ai_passes < 2 and not running('ai')
                        and (self.pages > first_page or not jobs and not self.queue)
                        and spent + searching * 2 < max_calls and len(self.queue) < QUEUE_ENOUGH):
                    known = {row['Website'] for row in self.rows()}
                    future = search_pool.submit(ai_listing_urls, self.regions, self.industry, self.submission_type,
                                                deeper=bool(self.ai_passes), known_sites=known)
                    self.ai_passes += 1
                    self.calls += 1
                    jobs[future] = ('ai', None, clock())
                # Avoid checking far more pages than the remaining target could need.
                while running('page') < min(PAGE_WORKERS, max_pages - checked):
                    candidate = self.next_candidate()
                    if candidate is None:
                        break
                    future = page_pool.submit(assess, candidate.url, self.accepted_regions, self.industry,
                                              self.submission_type)
                    jobs[future] = ('page', candidate, clock())
                if not jobs and self.waiting() and not self.provider():
                    sleep(min(1, PAUSE_SECONDS))
                    yield self.progress('searching')
                    continue
                if not jobs:
                    if self.queries and self.provider() or self.ai_passes < 2:
                        self.stop_reason = 'searches'
                    else:
                        self.stop_reason = 'provider' if not self.provider() and self.queries else 'exhausted'
                    break
                finished, _ = wait(jobs, timeout=2, return_when=FIRST_COMPLETED)
                additions = []
                for future in finished:
                    kind, item, _ = jobs.pop(future)
                    self.receive(kind, item, future, additions)
                now = clock()
                for future, (kind, item, since) in list(jobs.items()):
                    if kind == 'page' and now - since > CHECK_TIMEOUT:
                        del jobs[future]
                        future.cancel()
                        self.take_check(item, result(item.url, 'timed out', 'The publisher took too long to respond.'))
                stage = 'checking' if running('page') else 'roundups' if running('roundup') else 'searching'
                update = self.progress(stage)
                if additions:
                    update['rows'] = additions
                yield update
        finally:
            # Unfinished work goes back in line for Find more.
            for future, (kind, item, _) in jobs.items():
                future.cancel()
                if kind == 'page':
                    self.attempts[domain(item.url)] -= 1
                    self.queue.append(item)
                elif kind == 'search':
                    self.queries.append(item[0])
                elif kind == 'roundup':
                    self.roundup_queue.append(item[0])
                elif kind == 'ai':
                    self.ai_passes -= 1
            self.elapsed = round(clock() - started, 1)
            self.touched = monotonic()

    def receive(self, kind, item, future, additions):
        try:
            value = future.result()
        except (RequestException, ValueError, UnicodeError, RecursionError, AssertionError) as error:
            if kind == 'page':
                value = result(item.url, UNREACHABLE, 'The page could not be read.')
            elif kind == 'ai':
                self.ai_failed, self.ai_passes = True, 2
                return
            elif kind == 'roundup':
                (base, url, heading, regions), _ = item
                if base > 0:
                    self.roundup_queue.append((-1, url, heading, regions))
                return
            else:
                raise error
        if kind == 'page':
            additions.extend(self.take_check(item, value))
        elif kind == 'search':
            self.take_search(*item, value)
        elif kind == 'roundup':
            self.take_roundup(item[1], value)
        elif kind == 'ai':
            for url in value:
                self.enqueue(url, self.regions[0], 'AI search', 7)


class RunStore:
    """Keep recent runs in memory for Find more."""

    def __init__(self, limit=12, lifetime=1800):
        self.limit, self.lifetime = limit, lifetime
        self.runs, self.lock = {}, Lock()

    def add(self, run):
        with self.lock:
            now = monotonic()
            idle = sorted((item for item in self.runs.values() if not item.lock.locked()), key=lambda item: item.touched)
            for item in idle:
                if now - item.touched > self.lifetime or len(self.runs) >= self.limit:
                    self.runs.pop(item.id, None)
            self.runs[run.id] = run

    def get(self, run_id):
        with self.lock:
            run = self.runs.get(run_id) if isinstance(run_id, str) else None
            return run if run and monotonic() - run.touched <= self.lifetime else None

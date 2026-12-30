"""Run one research job: search, page through productive queries, and verify publishers until a limit is reached."""
import re
from collections import Counter, defaultdict, deque
from concurrent.futures import FIRST_COMPLETED, wait
from dataclasses import asdict, dataclass
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlsplit

from requests import RequestException

from listingfinder.ai_discovery import ai_listing_urls, ai_search_enabled
from listingfinder.brief import Brief
from listingfinder.categories import BACKLINKS, CATEGORIES
from listingfinder.competitors import LISTING, confirm_presence
from listingfinder.credentials import SEARCH
from listingfinder.engine import (ACCESS_BLOCKED, ACTION_PATH, BLOCKED, BUSINESS_LISTING, ELIGIBLE, GLOBAL_SUBMISSION_TYPES, GONE, INELIGIBLE,
                    INFO_PATH, IRRELEVANT, LIVE, NO_ROUTE, PAID_ONLY, PREVIOUS, REJECTED, UNCLEAR, UNCONFIRMED, UNREACHABLE, UNVERIFIED,
                    VERIFIED, assess, country_of, domain, result)
from listingfinder.queries import Query, expand, plan_queries, too_similar
from listingfinder.regional_search import NON_DIRECTORY_HOSTS, ROUNDUP_PATH, directory_roundups, directory_search_hit, roundup_links
from listingfinder.scoring import assess_quality
from listingfinder.search_provider import EMPTY, FINAL, NO_BUDGET, OK, RATE_LIMITED, KeyedSearch, configured_providers
from listingfinder.settings import BRAVE, Limits, price_per_request, saturation_searches

CHECK_TIMEOUT = 75
QUEUE_ENOUGH = 40
# Wait this long before trying a silent search engine again, up to PAUSES times per run.
PAUSE_SECONDS = 20
PAUSES = 2
MOST_RELATED = 12
WAVES = 3
# The longest one request to a search provider can take.
LAST_REQUEST_SECONDS = 30
TIMED_OUT = 'timed out'
STATUS = {VERIFIED: LIVE, UNCONFIRMED: ELIGIBLE, BLOCKED: ACCESS_BLOCKED, UNREACHABLE: UNVERIFIED, TIMED_OUT: UNVERIFIED,
          UNCLEAR: UNVERIFIED, INELIGIBLE: IRRELEVANT, NO_ROUTE: REJECTED, GONE: REJECTED, PAID_ONLY: REJECTED}
REVIEW = (ELIGIBLE, ACCESS_BLOCKED, UNVERIFIED)
OUTCOME_LABELS = {VERIFIED: 'Submission page confirmed', PAID_ONLY: 'Price does not fit', UNCONFIRMED: 'Needs review',
                  NO_ROUTE: 'No submission page found', BLOCKED: 'Blocked to automated checks', GONE: 'Page not found',
                  UNREACHABLE: 'Page could not be read', INELIGIBLE: 'Not eligible', TIMED_OUT: 'Check timed out',
                  UNCLEAR: 'Not clearly a directory', 'excluded': 'Excluded domain', 'duplicate': 'Publisher already listed'}
ROUNDUP_TITLE = re.compile(
    r'\b(?:\d{2,}\+?|top|best|list of|free|high[- ](?:da|authority))\b.{0,70}\b(?:sites|directories|websites|platforms|citations|sources|marketplaces|associations|chambers)\b', re.I)
CONTENT_SIGNAL = re.compile(r'submi|contribut|write for|guest|publish|upload|post|share|add|create|directory|bookmark|wiki|classified|profile', re.I)
STRONG_HIT = re.compile(r'\b(?:add|list|submit|register|claim|join)\b.{0,30}\b(?:business|company|listing|supplier|member)|write for us|guidelines|become a', re.I)
OWN_INVITATION = re.compile(r'\b(?:add|list|submit|register|claim) your (?:business|company|listing)\b', re.I)
SEARCH_MESSAGES = {
    'industry': 'Searching industry-specific directories', 'niche': 'Searching industry-specific directories',
    'local language': 'Searching in local languages', 'roundup': 'Looking for directory roundup pages', 'competitor': 'Discovering competitor listings',
    'own listings': 'Checking where your business is already listed', 'places': 'Searching regional directories',
    'national': 'Searching regional directories', 'chamber': 'Searching chambers of commerce', 'association': 'Searching trade associations',
    'similar': 'Following up productive finds', 'related': 'Following up productive finds', 'learned': 'Following up productive finds', 'guidelines': 'Searching contributor pages'}


RELATED_DIRECTORY = re.compile(r'\b(?:director(?:y|ies)|yellow pages|listing (?:sites?|websites?|portals?)|(?:business|company|free) listings?|citations?|(?:add|submit|list|register) (?:my |your )?(?:business|company))\b', re.I)
QUESTION = re.compile(r'^(?:what|how|is|are|which|why|can|do|does|who)\b|\b(?:jobs?|salary|login|pdf|excel|download)\b', re.I)


def shown_name(provider):
    """The page names only Serper and free search. The owner's second provider is a server setting."""
    return 'Backup search' if provider == BRAVE else provider


@dataclass
class Candidate:
    url: str
    region: str
    source: str
    base: float
    known: str = ''
    retried: bool = False
    query: str = ''
    depth: int = 0


@dataclass
class Roundup:
    url: str
    heading: str
    regions: list
    base: float
    depth: int = 1
    retried: bool = False


@dataclass
class Presence:
    """A search result that may show where a competitor, or the client, is listed."""
    url: str
    name: str
    site: str
    region: str
    own: bool = False


class DiscoveryRun:
    """All state for one research job, so it can pause, survive a restart and carry on."""
    SAVED = ('id', 'target', 'step', 'excluded', 'seen', 'closed', 'verified', 'previous', 'others', 'checked', 'duplicates', 'roundup_publishers',
             'attempts', 'family_new', 'family_calls', 'family_verified', 'source_checked', 'source_found', 'region_calls', 'candidate_sites',
             'calls', 'billed', 'spent', 'related_used', 'searches', 'failed_searches', 'pages', 'raw_results', 'repeats', 'elapsed', 'stop_reason', 'wave', 'tried',
             'titles', 'query_stats', 'presence', 'own_listings', 'mentions', 'session', 'context', 'ai_passes', 'disabled', 'web_candidates', 'user_keys', 'control_hash')

    def __init__(self, brief, *, excluded=(), reviewed=(), limits=None, listing_key, known=(), providers=None, context=None):
        self.id = token_urlsafe(16)
        self.lock = Lock()
        self.budget_lock = Lock()
        self.brief, self.limits = brief, limits or Limits(50, 100, 900, 900)
        self.category = CATEGORIES[brief.category]
        self.excluded = set(excluded)
        self.listing_key = listing_key
        self.context = context or {}
        self.business = brief.submission_type == BUSINESS_LISTING
        self.accepted_regions = tuple(brief.regions) + (
            ('Global',) if brief.submission_type in GLOBAL_SUBMISSION_TYPES and 'Global' not in brief.regions else ())
        self.step = self.target = self.limits.target
        self.providers = providers if providers is not None else configured_providers()
        # A visitor's keys, only while the run is active. `user_keys` is the flag that is saved.
        self.credentials, self.user_keys, self.control_hash, self.sent = None, '', '', set()
        self.pause_limit = 0  # seconds a paused run may wait, 0 for no limit
        self.paused, self.pauses = {}, defaultdict(int)
        self.disabled, self.misses, self.provider_status = {}, defaultdict(int), defaultdict(lambda: defaultdict(int))
        self.control = 'run'
        self.queries = plan_queries(brief)
        self.tried = [query.text for query in self.queries]
        self.wave = 0
        self.recent = deque(maxlen=saturation_searches())
        self.queue, self.presence_queue, self.roundup_queue = [], [], []
        self.seen, self.closed, self.attempts, self.candidate_sites = set(), set(), defaultdict(int), set()
        self.verified, self.previous, self.others, self.checked = {}, {}, {}, {}
        self.duplicates, self.repeats, self.raw_results = set(), 0, 0
        self.presence, self.own_listings, self.mentions = {}, {}, {}
        self.family_new, self.family_calls, self.family_verified = defaultdict(int), defaultdict(int), defaultdict(int)
        self.source_checked, self.source_found = defaultdict(int), defaultdict(int)
        self.region_calls = defaultdict(int)
        self.query_stats, self.titles = {}, []
        self.roundups_seen, self.roundup_publishers = set(), set()
        self.ai_passes = 0 if ai_search_enabled() and brief.category != BACKLINKS else 2
        self.ai_failed = False
        self.calls = self.billed = self.searches = self.failed_searches = self.pages = self.web_candidates = 0
        self.spent, self.related_used = 0.0, 0
        self.unsettled = 0.0  # price of paid requests sent and not yet known to be billed
        self.jobs = {}
        self.elapsed, self.stop_reason, self.activity = 0.0, '', 'Analyzing business requirements'
        self.session = {'calls': 0, 'spent': 0.0, 'billed': 0, 'pages': 0, 'seconds': 0.0}
        for row in reviewed:
            self.add_known(row['Submission URL'], row['Search region'], row, 20)
        for item in known:
            self.add_known(item['url'], item['region'], item.get('row'), 15)
        if self.business and brief.category in ('general', 'citations', 'industry', 'competitors'):
            for (url, heading), served in directory_roundups(brief.regions, []).items():
                self.add_roundup(Roundup(url, heading, served, 5))

    # The visitor's own keys
    def use_keys(self, credentials):
        """Take a visitor's keys for this session. release_keys() drops them when the work ends."""
        self.credentials, self.user_keys = credentials, credentials.kind
        self.providers = configured_providers(credentials)
        # An earlier key may have been rejected or used up. This one deserves a fresh start.
        self.disabled = {name: status for name, status in self.disabled.items() if status not in FINAL}
        for statuses in self.provider_status.values():
            for status in FINAL:
                statuses.pop(status, None)
        # AI discovery needs the owner's OpenAI key, which a visitor's run must not use.
        self.ai_passes, self.ai_failed = 2, False

    def release_keys(self):
        """Forget the visitor's keys, and everything that refers to them, once no request is under way."""
        if not self.user_keys:
            return
        keyed = [item for item in self.providers if isinstance(item, KeyedSearch)]
        for item in keyed:
            item.close()
        try:
            wait(self.sent, timeout=LAST_REQUEST_SECONDS)
        finally:
            for item in keyed:
                item.key = ''
            if self.credentials:
                self.credentials.clear()
            self.credentials, self.providers, self.jobs, self.sent = None, [], {}, set()

    # Identity and intake
    def identity(self, row):
        return row['Website'] if self.business else self.listing_key(row['Submission URL'])

    def add_known(self, url, region, row, base):
        """Queue a remembered listing. It shows as previously verified until today's check confirms it."""
        site = domain(url)
        if site in self.excluded:
            return
        if row:
            key = self.identity(row)
            if key in self.previous:
                return
            row = dict(row, Verification=PREVIOUS)
            row.pop('downloaded', None)
            row['Search region'] = region
            self.previous[key] = assess_quality(row, self.brief)
        self.enqueue(url, region, 'known directories', base, known='known')

    def enqueue(self, url, region, source, base, known='', query='', depth=0):
        page = self.listing_key(url)
        if not page:
            return False
        site = domain(url)
        if not site or '.' not in site:
            return False
        if page in self.seen:
            self.repeats += 1
            return False
        if site in self.excluded:
            self.duplicates.add(site)
            return False
        if self.business and site.split('.', 1)[0] in NON_DIRECTORY_HOSTS:
            return False
        fresh = site not in self.candidate_sites
        self.seen.add(page)
        self.candidate_sites.add(site)
        if not fresh:
            self.repeats += 1
        if site in self.closed and self.business:
            return False
        if ACTION_PATH.search(urlsplit(url).path):
            base += 2
        self.queue.append(Candidate(url, region, source, base, known, query=query, depth=depth))
        return fresh

    def add_roundup(self, roundup):
        key = (self.listing_key(roundup.url), roundup.heading)
        if (roundup.depth <= self.limits.depth and key not in self.roundups_seen
                and len(self.roundups_seen) < 12 + self.step // 3):
            self.roundups_seen.add(key)
            self.roundup_queue.append(roundup)

    def next_candidate(self):
        while self.queue:
            def score(item):
                checked = self.source_checked[item.source]
                return item.base + (4 * self.source_found[item.source] / checked if checked >= 5 else 1)
            item = max(self.queue, key=score)
            self.queue.remove(item)
            site = domain(item.url)
            # Two different pages of one publisher are enough to judge it.
            if site in self.excluded or self.attempts[site] >= 2 or self.business and site in self.closed:
                continue
            self.attempts[site] += 1
            return item
        return None

    # Budgets
    def permit(self, provider):
        """Take one request from the budget. Called before every request, including retries."""
        with self.budget_lock:
            # A larger result page takes two credits, and the budget counts credits.
            credits = getattr(provider, 'credits', 1)
            if self.control == 'stop' or self.session['calls'] + credits > self.limits.requests or self.over_cost(provider):
                return False
            self.session['calls'] += credits
            self.calls += credits
            self.unsettled += credits * self.price(provider)
            return True

    @staticmethod
    def price(provider):
        return price_per_request(provider.name) if getattr(provider, 'paid', False) else 0.0

    def over_cost(self, provider):
        price = self.price(provider) * getattr(provider, 'credits', 1)
        return bool(price and self.limits.cost and self.session.get('spent', 0) + self.unsettled + price > self.limits.cost + 1e-9)

    def settle_bill(self, provider, page):
        """Replace the reserved cost of finished requests with what the provider bills for them."""
        with self.budget_lock:
            price = self.price(provider)
            self.unsettled = max(0.0, self.unsettled - page.calls * price)
            self.billed += page.billed
            self.session['billed'] = self.session.get('billed', 0) + page.billed
            self.spent += page.billed * price
            self.session['spent'] = self.session.get('spent', 0) + page.billed * price

    def cost(self):
        return round(self.spent, 4)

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
        busiest = max(self.region_calls.values(), default=0)

        def score(query):
            calls = self.family_calls[query.family]
            gain = min(5, (self.family_new[query.family] * 0.5 + self.family_verified[query.family] * 3) / calls) if calls else 2
            # Give neglected locations a turn when one location dominates.
            return query.base + gain + min(2, (busiest - self.region_calls[query.region]) * 0.15)
        query = max(self.queries, key=score)
        self.queries.remove(query)
        return query

    def stats(self, query):
        return self.query_stats.setdefault(query.text, {
            'family': query.family, 'region': query.region, 'requests': 0, 'results': 0, 'new': 0, 'duplicates': 0,
            'verified': 0, 'rejected': 0, 'review': 0})

    def take_search(self, query, provider, page):
        self.settle_bill(provider, page)
        if page.status == NO_BUDGET:
            self.queries.append(query)
            return
        self.searches += 1
        self.provider_status[provider.name][page.status] += 1
        self.family_calls[query.family] += 1
        self.region_calls[query.region] += 1
        stats = self.stats(query)
        stats['requests'] += page.calls
        if page.status in FINAL:
            self.disabled[provider.name] = page.status
        elif page.status == OK:
            self.misses[provider.name] = 0
        else:
            self.misses[provider.name] += 1
            limit = {EMPTY: 10, RATE_LIMITED: 2}.get(page.status, 4)
            if self.misses[provider.name] >= limit:
                self.misses[provider.name] = 0
                if self.pauses[provider.name] < PAUSES:
                    self.pauses[provider.name] += 1
                    self.paused[provider.name] = monotonic() + PAUSE_SECONDS
                elif self.paused.get(provider.name, 0) <= monotonic():
                    self.disabled[provider.name] = page.status if page.status == RATE_LIMITED else 'not responding'
        if page.status not in (OK, EMPTY):
            self.failed_searches += 1
            if self.provider() and self.provider() is not provider:
                query.page = 1
                self.queries.append(query)
            elif not query.retried and provider.name not in self.disabled:
                query.retried = True
                self.queries.append(query)
            return
        fresh, before = 0, self.repeats
        self.raw_results += len(page.hits)
        stats['results'] += len(page.hits)
        for position, hit in enumerate(page.hits):
            fresh += self.take_hit(query, hit, position)
        stats['new'] += fresh
        stats['duplicates'] += self.repeats - before
        self.family_new[query.family] += fresh
        self.recent.append((query.family, fresh, len(self.verified)))
        # A page of repeats means the engine has nothing further for this wording.
        share = fresh / max(1, len(page.hits))
        if page.more and fresh >= 2 and share >= 0.2 and query.page < provider.max_page:
            following = Query(**asdict(query) | {'page': query.page + 1, 'base': min(9, 4 + 6 * share), 'retried': False})
            self.queries.append(following)
        if fresh >= 3 and not query.subject:
            self.take_related(query, page.related)

    def take_related(self, query, texts):
        """The search engine names related searches for free. Keep those that look for submission sites."""
        for text in texts:
            wanted = RELATED_DIRECTORY.search(text) if self.business else CONTENT_SIGNAL.search(text)
            if self.related_used >= MOST_RELATED or not wanted or QUESTION.search(text) or too_similar(text, self.tried):
                continue
            self.related_used += 1
            self.tried.append(text)
            self.queries.append(Query(text, query.region, 'related', 6.5))

    def take_hit(self, query, hit, position):
        url, title = hit['href'], hit['title']
        path = urlsplit(url).path
        if query.subject:
            return self.take_presence(query, hit)
        if (ROUNDUP_TITLE.search(title) and path.strip('/')) or ROUNDUP_PATH.search(path):
            known = len(self.roundups_seen)
            self.add_roundup(Roundup(url, '', [query.region], 4 - position * 0.1))
            added = int(len(self.roundups_seen) > known)
            # "Free Business Listing Sites in India | List Your Business" can be a directory's own submission page.
            if self.business and ACTION_PATH.search(path) and OWN_INVITATION.search(title) and not INFO_PATH.search(path):
                return max(added, int(self.enqueue(url, query.region, query.family, 6 - position * 0.1, query=query.text)))
            self.seen.add(self.listing_key(url))
            return added
        context = f'{title} {hit["body"]} {path}'
        relevant = (directory_search_hit(hit) or bool(self.category.accepts and self.category.accepts.search(title))
                    or bool(STRONG_HIT.search(context))) if self.business else CONTENT_SIGNAL.search(context)
        if not relevant:
            return 0
        # Check likely submission pages first and articles last.
        base = 6 - position * 0.1 + bool(STRONG_HIT.search(context)) - 2.5 * bool(INFO_PATH.search(path))
        return int(self.enqueue(url, query.region, query.family, base, query=query.text))

    def take_presence(self, query, hit):
        own = query.family == 'own listings'
        site = next((item['domain'] for item in self.brief.competitors
                     if (item['name'] or item['domain']) == query.subject), '') if not own else self.context.get('domain', '')
        page, host = self.listing_key(hit['href']), domain(hit['href'])
        if not page or not host or host == site or host in self.excluded and not own or any(item.url == hit['href'] for item in self.presence_queue):
            return 0
        if f'{query.subject}|{page}' in self.seen:
            self.repeats += 1
            return 0
        self.seen.add(f'{query.subject}|{page}')
        self.presence_queue.append(Presence(hit['href'], query.subject, site, query.region, own))
        return 1

    def receive_presence(self, item, proof):
        if not proof:
            return
        site = proof['site']
        if item.own:
            if proof['kind'] == LISTING:
                self.own_listings[site] = proof['url']
            return
        entry = {'Competitor': item.name, 'Page URL': proof['url'], 'Website': site, 'Type': 'Business profile' if proof['kind'] == LISTING else 'Mention',
                 'Links to competitor': 'Yes' if proof['link'] else 'No', 'Evidence': proof['evidence'], 'Page title': proof['title']}
        self.mentions.setdefault(f"{item.name}|{self.listing_key(proof['url'])}", entry)
        if proof['kind'] == LISTING:
            self.presence.setdefault(site, {}).setdefault(item.name, proof['url'])
            address = urlsplit(proof['url'])
            if self.brief.category != BACKLINKS:
                self.enqueue(f'{address.scheme}://{address.netloc}/', item.region, 'competitor listings', 9)

    def take_roundup(self, roundup, urls):
        for index, url in enumerate(urls):
            if ROUNDUP_PATH.search(urlsplit(url).path):
                self.add_roundup(Roundup(url, '', roundup.regions, 1, roundup.depth + 1))
                continue
            self.roundup_publishers.add(domain(url))
            self.enqueue(url, roundup.regions[0], 'roundup', 3 - index * 0.005, query=f'Roundup: {roundup.url}', depth=roundup.depth)

    # Adaptation
    def adapt(self):
        """Plan more searches when the current ones run low or stop producing."""
        if self.wave >= WAVES or self.brief.category == BACKLINKS or len(self.queries) >= 6 and not self.unproductive():
            return False
        self.wave += 1
        self.activity = 'Generating search queries'
        rows = list(self.verified.values())
        served = Counter(region for row in rows for region in row['Locations served'])
        weakest = sorted(self.brief.regions, key=lambda region: served[region])
        weak = weakest[:max(1, len(weakest) // 2)] if len(weakest) > 1 else []
        general = sum('Specialises' not in (row.get('Industry fit') or '') for row in rows)
        generic = bool(rows and self.brief.topics() and general >= 0.7 * len(rows))
        sites = [row['Website'] for row in sorted(rows, key=lambda row: -(row.get('Quality Score') or 0))]
        added = expand(self.brief, self.wave, self.tried, self.titles, sites, weak, generic)
        self.tried.extend(query.text for query in added)
        self.queries.extend(added)
        return True

    def unproductive(self):
        """The last searches, across several strategies, brought almost nothing new."""
        if len(self.recent) < self.recent.maxlen:
            return False
        families = {family for family, _, _ in self.recent}
        fresh = sum(count for _, count, _ in self.recent)
        gained = len(self.verified) - self.recent[0][2]
        return len(families) >= 3 and fresh < 0.75 * len(self.recent) and gained <= max(1, len(self.recent) // 12)

    # Verification
    def take_check(self, candidate, checked):
        if candidate.known and checked['outcome'] in (UNREACHABLE, TIMED_OUT) and not candidate.retried:
            # Give a known listing a second try later in the run.
            candidate.retried, candidate.base = True, -5
            self.attempts[domain(candidate.url)] -= 1
            self.queue.append(candidate)
            return []
        self.pages += 1
        self.session['pages'] += 1
        if not candidate.known:
            self.web_candidates += 1
        self.source_checked[candidate.source] += 1
        site, landed = domain(candidate.url), domain(checked['url'])
        outcome, row, update = checked['outcome'], checked['row'], []
        if landed in self.excluded:
            outcome, row = 'excluded', None
            self.duplicates.add(landed)
        if row:
            key = self.identity(row)
            if key in self.verified or self.business and landed in self.closed or self.same_directory(row):
                outcome = 'duplicate'
                self.repeats += 1
            else:
                self.accept(candidate, key, row)
                update.append(row)
                self.closed.update((site, landed))
        else:
            update = self.settle(candidate, checked, outcome, site, landed)
        if checked.get('resource') and self.business:
            self.add_roundup(Roundup(checked['url'], '', [candidate.region], 2, candidate.depth + 1))
        stats = self.query_stats.get(candidate.query)
        if stats:
            group = 'verified' if outcome == VERIFIED else 'review' if STATUS.get(outcome) in REVIEW else 'rejected'
            stats[group] += 1
        if outcome in (BLOCKED, 'excluded', INELIGIBLE, PAID_ONLY):
            self.closed.add(site)
        self.checked[self.listing_key(candidate.url)] = {
            'Page URL': candidate.url, 'Search region': candidate.region, 'Outcome': OUTCOME_LABELS.get(outcome, 'Needs review'),
            'Reason': '' if outcome == VERIFIED else checked['reason'], 'Pricing status': checked['pricing'],
            'Evidence URL': checked['evidence']}
        return update

    def same_directory(self, row):
        """The same brand on another national domain is one directory unless it is a separate edition."""
        if not self.business:
            return False
        name, label = (row.get('Directory name') or '').casefold(), row['Website'].split('.')[0]
        for other in self.verified.values():
            if other['Website'].split('.')[0] != label or len(label) < 4:
                continue
            if name == (other.get('Directory name') or '').casefold() and set(row['Locations served']) <= set(other['Locations served']):
                return True
        return False

    def accept(self, candidate, key, row):
        saved = self.previous.pop(key, None)
        if saved:
            row.update({name: saved[name] for name in ('DA', 'PA', 'Spam score', 'Metric provider', 'Metric date', 'Metric source', 'PA scope', 'PA URL')
                        if saved.get(name) is not None})
            row['Status'] = f"{row['Status']}. First verified on {saved.get('Checked on', 'an earlier date')}."
        row['Discovery source'], row['Discovery query'] = candidate.source, candidate.query
        assess_quality(row, self.brief)
        self.verified[key] = row
        self.others.pop(row['Website'], None)
        self.source_found[candidate.source] += 1
        self.family_verified[candidate.source] += 1
        self.titles.append(row.get('Directory name', '') + ' ' + ' '.join(row.get('Evidence', [])[-1:]))

    def settle(self, candidate, checked, outcome, site, landed):
        """Record a candidate that did not pass, or update a remembered listing."""
        reason = checked['reason']
        if outcome == 'excluded':
            return []
        key = next((key for key, row in self.previous.items() if row['Website'] == site), None) if candidate.known else None
        if key is not None:
            row = self.previous[key]
            moved = landed != row['Website']
            if not moved and outcome in (NO_ROUTE, UNCONFIRMED, UNCLEAR, UNREACHABLE, TIMED_OUT, BLOCKED):
                # The dated record stands, but nothing today confirms it, so it does not count.
                row['Status'] = f"Verified on {row['Checked on']}. Not confirmed today: {reason}"
                self.closed.add(site)
                assess_quality(row, self.brief)
                return [row]
            del self.previous[key]
            reason = f"Verified on {row['Checked on']}, but " + ('it now leads to another website.' if moved else reason[:1].lower() + reason[1:])
        status = STATUS.get(outcome, UNVERIFIED)
        if any(row['Website'] == site for row in self.verified.values()):
            return []
        entry = {'Submission URL': checked['url'], 'Website': site, 'Search region': candidate.region, 'Submission Type': self.brief.submission_type,
                 'Verification': status, 'Outcome': OUTCOME_LABELS.get(outcome, 'Needs review'), 'Pricing status': checked['pricing'],
                 'Reason': reason, 'Evidence URL': checked['evidence'], 'Discovery source': candidate.source, 'Discovery query': candidate.query}
        earlier = self.others.get(site)
        order = (ELIGIBLE, ACCESS_BLOCKED, UNVERIFIED, IRRELEVANT, REJECTED)
        if not earlier or order.index(status) < order.index(earlier['Verification']):
            self.others[site] = assess_quality(entry, self.brief)
        return []

    # Reporting
    def count(self):
        return len(self.mentions) if self.brief.category == BACKLINKS else len(self.verified)

    def with_presence(self, row):
        """Add what is known about competitors and the client on this directory."""
        found = self.presence.get(row['Website'], {})
        asked = bool(self.brief.business_name)
        own = self.own_listings.get(row['Website'])
        return dict(row, **{'Competitor presence': list(found), 'Competitor listing URL': next(iter(found.values()), ''),
                            'Client listing status': f'Listed: {own}' if own else 'No listing found' if asked else 'Not checked'})

    def rows(self):
        return [self.with_presence(row) for row in (*self.verified.values(), *self.previous.values())]

    def pending_rows(self):
        return [self.with_presence(row) for row in self.others.values() if row['Verification'] in REVIEW]

    def rejected_rows(self):
        return [row for row in self.others.values() if row['Verification'] not in REVIEW]

    def pending_total(self):
        return sum(row['Verification'] in REVIEW for row in self.others.values())

    def can_continue(self):
        return bool(self.queue or self.roundup_queue or self.presence_queue or self.ai_passes < 2
                    or self.wave < WAVES and self.brief.category != BACKLINKS and self.searchable()
                    or self.queries and self.searchable())

    def searchable(self):
        # A visitor sends the keys again for Find more, so a rejected or used up key can be replaced.
        return bool(self.user_keys or self.provider() or {'not responding', RATE_LIMITED} & set(self.disabled.values()))

    def progress(self, stage='checking'):
        rejected = len(self.others) - self.pending_total()
        return {'stage': stage, 'activity': self.activity, 'completed': self.pages, 'total': self.pages + len(self.queue), 'run_id': self.id,
                'target': self.target, 'verified': self.count(), 'previous': len(self.previous), 'pending': self.pending_total(),
                'rejected': rejected, 'searches': self.searches, 'provider_calls': self.calls, 'pages_checked': self.pages,
                'raw_results': self.raw_results, 'unique_candidates': len(self.candidate_sites), 'repeats': self.repeats, 'queued': len(self.queue),
                'budget_used': self.session['calls'], 'budget_left': max(0, self.limits.requests - self.session['calls']),
                'user_keys': self.user_keys, 'credits_used': self.session.get('billed', 0), 'cost': self.cost(), 'elapsed': round(self.elapsed, 1), 'state': self.control, 'stop_reason': self.stop_reason}

    def exclude(self, domains):
        self.excluded.update(domains)
        for name in ('verified', 'previous', 'others', 'mentions'):
            setattr(self, name, {key: row for key, row in getattr(self, name).items() if row['Website'] not in self.excluded})

    def extend(self):
        """Give Find more a fresh budget and, when the target was reached, a higher target."""
        if self.count() >= self.target:
            self.target = self.count() + self.step
        self.session = {'calls': 0, 'spent': 0.0, 'billed': 0, 'pages': 0, 'seconds': 0.0}
        self.recover()
        self.recent.clear()
        if self.stop_reason == 'saturated' and self.wave >= WAVES:
            self.wave = WAVES - 1

    def recover(self):
        """Engines often recover after a pause. Rejected keys and spent quotas do not."""
        for name in [name for name, status in self.disabled.items() if status in ('not responding', RATE_LIMITED)]:
            del self.disabled[name]
        self.misses.clear()
        self.pauses.clear()
        self.paused.clear()

    def message(self):
        noun = 'public competitor mentions' if self.brief.category == BACKLINKS else {
            'free': 'live-verified free listings', 'paid': 'live-verified paid listings'}.get(self.brief.pricing, 'live-verified listings')
        verified = f'{self.count()} of {self.target} {noun} found.'
        if self.stop_reason == 'target':
            verified = f'Target reached. {self.count()} {noun} found.'
        reason = {'target': '', 'searches': f'Search budget reached ({self.limits.requests} requests).', 'cost': f'Cost limit reached (${self.limits.cost:.2f}).',
                  'pages': f'Website check budget reached ({self.limits.pages} checks).', 'time': f'Time limit reached ({round(self.limits.seconds / 60, 1):g} minutes).',
                  'exhausted': 'Every planned search and source was used.', 'stopped': 'You stopped the research.',
                  'paused': f'The research was paused for more than {round(self.pause_limit / 60, 1):g} minutes, so it was stopped and your keys were cleared.',
                  'saturated': f'The last {self.recent.maxlen} searches across different strategies found almost nothing new.',
                  'provider': self.provider_reason()}.get(self.stop_reason, '')
        waiting, before = self.pending_total(), len(self.previous)
        review = f'{waiting} more {"candidate needs" if waiting == 1 else "candidates need"} review.' if waiting else ''
        earlier = f'{before} previously verified {"listing was" if before == 1 else "listings were"} not confirmed today.' if before else ''
        return ' '.join(filter(None, (verified, reason, earlier, review)))

    def provider_reason(self):
        status = set(self.disabled.values())
        if RATE_LIMITED in status:
            return 'The search provider kept limiting requests. Try Find more in a few minutes.'
        return 'Web search stopped responding. Try Find more in a few minutes.'

    def notices(self):
        notes = []
        for name, status in self.disabled.items():
            following = self.provider()
            own = 'Your key for ' if self.user_keys == SEARCH and status in FINAL else ''
            notes.append(f'{own}{shown_name(name)}: {status}.' + (f' Continued with {shown_name(following.name)}.' if following else ''))
        if self.ai_failed:
            notes.append('An extra discovery pass was unavailable.')
        return ' '.join(notes)

    def statistics(self):
        """Measure how well the searches worked."""
        checked = max(1, sum(self.source_checked.values()))
        seen = self.repeats + len(self.candidate_sites)
        rejected = len(self.others) - self.pending_total()
        return {'Search requests': self.calls, 'Billed search requests': self.billed, 'Searches completed': self.searches,
                'Searches failed': self.failed_searches, 'Raw search results': self.raw_results, 'Unique candidate websites': len(self.candidate_sites),
                'Duplicate candidates removed': self.repeats, 'Duplicate rate (%)': round(100 * self.repeats / max(1, seen), 1),
                'Websites checked': self.pages, 'Live verified': len(self.verified), 'Previously verified, not confirmed today': len(self.previous),
                'Needs manual review': self.pending_total(), 'Rejected or irrelevant': rejected,
                'Rejection rate (%)': round(100 * rejected / checked, 1), 'Verification success rate (%)': round(100 * len(self.verified) / checked, 1),
                'Live-verified listings per search request': round(len(self.verified) / self.calls, 2) if self.calls else None,
                'Search requests per live-verified listing': round(self.calls / len(self.verified), 2) if self.verified else None,
                'Query expansion rounds': self.wave, 'Directory roundups read': len(self.roundups_seen) - len(self.roundup_queue),
                'Research time (seconds)': round(self.elapsed, 1), 'Estimated search cost (US$)': self.cost()}

    # Execution
    def execute(self, search_pool, page_pool, *, clock=monotonic):
        """Yield progress until the target, a limit, or the end of the available sources."""
        limits, jobs = self.limits, {}
        self.jobs = jobs
        self.stop_reason = ''
        last, held = clock(), None
        yield self.progress('searching')

        def running(kind):
            return sum(job[0] == kind for job in jobs.values())
        try:
            while True:
                now = clock()
                if self.control == 'pause' and not jobs:
                    last = now
                    held = now if held is None else held
                    if self.pause_limit and now - held >= self.pause_limit:
                        self.stop_reason, self.control = 'paused', 'stop'
                        break
                    self.activity = 'Paused'
                    yield self.progress('paused')
                    sleep(0.25)
                    continue
                held = None
                self.elapsed += now - last
                self.session['seconds'] += now - last
                last = now
                self.stop_reason = self.reached(limits)
                if self.stop_reason:
                    break
                if self.control != 'pause':
                    self.start_work(jobs, running, search_pool, page_pool, clock)
                    if not jobs and self.waiting() and not self.provider():
                        self.activity = 'Waiting for the search provider'
                        sleep(min(1, PAUSE_SECONDS))
                        yield self.progress('searching')
                        continue
                    if not jobs:
                        if self.stop_reason or self.finish():
                            break
                        continue
                    if self.unproductive() and self.wave >= WAVES and not self.queue and not running('page'):
                        self.stop_reason = 'saturated'
                        break
                finished, _ = wait(jobs, timeout=1, return_when=FIRST_COMPLETED)
                additions = []
                for future in finished:
                    kind, item, _ = jobs.pop(future)
                    self.receive(kind, item, future, additions)
                now = clock()
                for future, (kind, item, since) in list(jobs.items()):
                    if kind == 'page' and now - since > CHECK_TIMEOUT:
                        del jobs[future]
                        future.cancel()
                        additions.extend(self.take_check(item, result(item.url, TIMED_OUT, 'The publisher took too long to respond.')))
                stage = 'checking' if running('page') else 'roundups' if running('roundup') else 'searching'
                update = self.progress(stage)
                if additions:
                    update['rows'] = [self.with_presence(row) for row in additions]
                yield update
        finally:
            self.elapsed = round(self.elapsed, 1)
            self.give_back(jobs)

    def reached(self, limits):
        if self.control == 'stop':
            return 'stopped'
        if self.count() >= self.target:
            return 'target'
        if self.session['seconds'] >= limits.seconds:
            return 'time'
        return 'pages' if self.session['pages'] >= limits.pages else ''

    def out_of_budget(self):
        """Return why no further paid search may start, or ''."""
        provider = self.provider()
        if self.session['calls'] + getattr(provider, 'credits', 1) > self.limits.requests:
            return 'searches'
        return 'cost' if self.over_cost(provider) else ''

    def enough_queued(self):
        """The websites already waiting should reach the target, so another search would be wasted."""
        checked = sum(self.source_checked.values())
        waiting = len(self.queue) + sum(job[0] == 'page' for job in self.jobs.values())
        return checked >= 30 and waiting * len(self.verified) / checked >= 1.5 * (self.target - self.count())

    def finish(self):
        """Nothing is running. Return True with a reason when the job is over."""
        blocked = self.out_of_budget()
        if (self.queries and self.searchable() or self.ai_passes < 2 or self.wave < WAVES) and blocked:
            self.stop_reason = blocked
        elif not blocked and self.provider() and self.adapt():
            return False
        elif not self.provider() and (self.queries or self.wave < WAVES):
            self.stop_reason = 'provider'
        else:
            self.stop_reason = 'saturated' if self.unproductive() else 'exhausted'
        return True

    def start_work(self, jobs, running, search_pool, page_pool, clock):
        limits = self.limits
        while self.roundup_queue and running('roundup') < 3 and len(self.queue) < QUEUE_ENOUGH:
            roundup = max(self.roundup_queue, key=lambda item: item.base)
            self.roundup_queue.remove(roundup)
            self.activity = 'Exploring directory roundup pages'
            future = page_pool.submit(roundup_links, roundup.url, self.excluded | self.closed, heading=roundup.heading)
            jobs[future] = ('roundup', roundup, clock())
        while self.presence_queue and running('presence') < 4:
            item = self.presence_queue.pop(0)
            self.activity = 'Discovering competitor listings'
            jobs[page_pool.submit(confirm_presence, item.url, item.name, item.site)] = ('presence', item, clock())
        provider = self.provider()
        if provider and not self.out_of_budget() and len(self.queue) < QUEUE_ENOUGH and self.searches and (
                len(self.queries) < 4 or self.unproductive()):
            self.adapt()
        searching = running('search')
        while (provider and self.queries and searching < provider.parallel and not self.out_of_budget() and not self.enough_queued()
               and self.session['calls'] + searching < limits.requests and len(self.queue) < QUEUE_ENOUGH):
            query = self.next_query()
            self.activity = SEARCH_MESSAGES.get(query.family, 'Searching business directories')
            future = search_pool.submit(provider.search, query.text, query.region, query.page, lambda chosen=provider: self.permit(chosen))
            jobs[future] = ('search', (query, provider), clock())
            searching += 1
        if (self.ai_passes < 2 and not running('ai') and (self.session['pages'] or not jobs and not self.queue)
                and len(self.queue) < QUEUE_ENOUGH and self.permit(None)):
            known = {row['Website'] for row in self.rows()}
            future = search_pool.submit(ai_listing_urls, self.brief.regions, self.brief.industry, self.brief.submission_type,
                                        deeper=bool(self.ai_passes), known_sites=known)
            self.ai_passes += 1
            jobs[future] = ('ai', None, clock())
        while running('page') < min(limits.workers, limits.pages - self.session['pages']):
            candidate = self.next_candidate()
            if candidate is None:
                break
            if not searching and not running('roundup'):
                self.activity = 'Verifying directory eligibility and submission URLs'
            jobs[page_pool.submit(assess, candidate.url, self.accepted_regions, self.brief)] = ('page', candidate, clock())

    def give_back(self, jobs):
        """Unfinished work goes back in line for Find more."""
        for future, (kind, item, _) in jobs.items():
            future.cancel()
            if kind == 'page':
                self.attempts[domain(item.url)] -= 1
                self.queue.append(item)
            elif kind == 'search':
                # A request already sent is billed. Its results stay cached for the next search.
                if not future.cancelled():
                    try:
                        self.settle_bill(item[1], future.result(timeout=5))
                    except Exception:  # Too slow to wait for, or failed; the usage record still counts it.
                        pass
                self.queries.append(item[0])
            elif kind == 'roundup':
                self.roundup_queue.append(item)
            elif kind == 'presence':
                self.presence_queue.append(item)
            elif kind == 'ai':
                self.ai_passes -= 1
        self.sent = {future for future, (kind, _, _) in jobs.items() if kind == 'search' and not future.done()}
        jobs.clear()
        self.unsettled = 0.0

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
                if not item.retried:
                    item.retried, item.base = True, -1
                    self.roundup_queue.append(item)
                return
            elif kind == 'presence':
                return
            else:
                raise error
        if kind == 'page':
            additions.extend(self.take_check(item, value))
        elif kind == 'search':
            self.take_search(*item, value)
        elif kind == 'roundup':
            self.take_roundup(item, value)
        elif kind == 'presence':
            self.receive_presence(item, value)
        elif kind == 'ai':
            for url in value:
                self.enqueue(url, self.brief.regions[0], 'AI search', 7)

    # Persistence
    def state(self):
        """Everything needed to carry on after a restart, as plain JSON values."""
        def plain(value):
            return sorted(value) if isinstance(value, set) else value
        pending = list(self.jobs.values())
        return {'fields': {name: plain(getattr(self, name)) for name in self.SAVED}, 'brief': self.brief.as_dict(), 'limits': self.limits.as_dict(),
                'queries': [asdict(item) for item in (*self.queries, *(job[1][0] for job in pending if job[0] == 'search'))],
                'queue': [asdict(item) for item in (*self.queue, *(job[1] for job in pending if job[0] == 'page'))],
                'roundup_queue': [asdict(item) for item in (*self.roundup_queue, *(job[1] for job in pending if job[0] == 'roundup'))],
                'presence_queue': [asdict(item) for item in (*self.presence_queue, *(job[1] for job in pending if job[0] == 'presence'))],
                'roundups_seen': sorted(map(list, self.roundups_seen))}

    @classmethod
    def restore(cls, state, listing_key):
        # A run that used a visitor's keys gets no provider until those keys are sent again, so it cannot use the owner's.
        own = {'providers': []} if state['fields'].get('user_keys') else {}
        run = cls(Brief(**state['brief']), limits=Limits(**state['limits']), listing_key=listing_key, **own)
        for name, value in state['fields'].items():
            if name not in cls.SAVED:
                continue  # Saved by a version that kept more.
            current = getattr(run, name)
            if isinstance(current, set):
                value = set(value)
            elif isinstance(current, defaultdict):
                value = defaultdict(current.default_factory, value)
            setattr(run, name, value)
        run.queries = [Query(**item) for item in state['queries']]
        run.queue = [Candidate(**item) for item in state['queue']]
        run.roundup_queue = [Roundup(**item) for item in state['roundup_queue']]
        run.presence_queue = [Presence(**item) for item in state['presence_queue']]
        run.roundups_seen = {tuple(item) for item in state['roundups_seen']}
        run.control = 'run'
        run.recover()
        return run

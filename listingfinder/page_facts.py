"""Read what a page says it is: a directory, an article, a portal, a parked domain or something else.

Page text is untrusted. It is only matched against patterns and is never treated as an instruction.
"""
import json
import re
from datetime import date
from urllib.parse import unquote, urljoin, urlsplit

from listingfinder.brief import GENERAL

SPACES = re.compile(r'\s+')


def clean(text, length=300):
    return SPACES.sub(' ', str(text or '')).strip()[:length]


class Page:
    """One fetched page with the facts later checks need."""

    def __init__(self, soup, url):
        self.soup, self.url = soup, url
        self.types = structured_types(soup)
        kind = soup.find('meta', property='og:type')
        self.article = bool({'article', 'blogposting', 'newsarticle', 'howto'} & self.types
                            or kind and str(kind.get('content', '')).lower() == 'article')
        self.title = clean(soup.title.get_text(' ', strip=True) if soup.title else '')
        self.h1 = clean(' '.join(tag.get_text(' ', strip=True) for tag in soup.find_all('h1')[:3]))
        description = soup.find('meta', attrs={'name': 'description'})
        self.description = clean(description.get('content') if description else '', 400)
        named = soup.find('meta', property='og:site_name')
        self.site_name = clean(named.get('content') if named else '', 80)
        # An empty page body with scripts means the browser builds the page.
        scripts = len(soup.find_all('script', src=True))
        for tag in soup(['script', 'style', 'noscript', 'template']):
            tag.decompose()
        self.text = ' '.join(soup.stripped_strings)
        self.scripted = scripts > 0 and len(self.text) < 1500
        parsed = urlsplit(url)
        self.host = (parsed.hostname or '').removeprefix('www.')
        self.path = parsed.path

    @property
    def headings(self):
        return f'{self.title} {self.h1}'

    @property
    def identity(self):
        """What the site calls itself."""
        return f'{self.title} {self.h1} {self.site_name} {re.sub(r"[-_.]+", " ", self.host)}'

    def main_text(self):
        """The page text without its menus."""
        return ' '.join(str(node).strip() for node in self.soup.find_all(string=True)
                        if node.strip() and not node.find_parent(['nav', 'footer', 'header', 'aside', 'title']))

    def links(self):
        for tag in self.soup.find_all('a', href=True):
            try:
                yield urljoin(self.url, tag['href']).split('#', 1)[0], tag
            except ValueError:
                continue


def structured_types(soup):
    found = set()

    def read(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, dict):
            kind = node.get('@type')
            found.update(str(item).lower() for item in (kind if isinstance(kind, list) else [kind]) if item)
            for value in node.values():
                read(value, depth + 1)
        elif isinstance(node, list):
            for value in node[:40]:
                read(value, depth + 1)
    for tag in soup.find_all('script', type='application/ld+json')[:8]:
        try:
            read(json.loads(tag.string or ''))
        except (ValueError, RecursionError):
            continue
    return found


DIRECTORY = re.compile(
    r'\b(?:director(?:y|ies)|yellow ?pages|business listings?|company listings?|listings? (?:site|website|portal)|classifieds?|marketplace'
    r'|find (?:a |an |the |local |trusted |top |best |verified )*(?:business(?:es)?|compan(?:y|ies)|suppliers?|manufacturers?|professionals?|services?|shops?|stores?)'
    r'|(?:companies|businesses|suppliers|manufacturers|exporters|importers) (?:in|across|from|near|database|list)|b2b (?:portal|platform|marketplace|directory)'
    r'|local (?:search|businesses|guide)|business (?:database|portal|guide|finder|search)|city guide|buyers.? guide|trade portal|supplier (?:search|network|discovery)'
    r'|branchenbuch|firmenverzeichnis|annuaire|bedrijvengids|guia (?:comercial|de empresas)|directorio|elenco aziende|katalog firm|firma rehberi'
    r'|دليل (?:الشركات|الأعمال|التجاري)|निर्देशिका)\b', re.I)
MEMBER_BODY = re.compile(r'\b(?:chambers? of commerce|associations?|federation|council|guild|confederation|society)\b', re.I)
PROFILE_PATH = re.compile(
    r'/(?:listings?|compan(?:y|ies)|business(?:es)?|biz|profiles?|suppliers?|vendors?|stores?|shops?|places?|members?|directory|dir|firma|empresa|entreprise'
    r'|details?|manufacturers?|exporters?|agenc(?:y|ies)|providers?|sellers?|c|b)/[^/?#]{3,}', re.I)
CATEGORY_PATH = re.compile(r'/(?:categor(?:y|ies)|cat|industr(?:y|ies)|sectors?|locations?|cit(?:y|ies)|browse|directory|services?|tags?|listing-category)/[^/?#]+', re.I)
LISTING_VERB = re.compile(r'(?:^|[/_-])(?:add|submit|create|new|register|sign-?up|join|claim|post|list-your|list_your|get-?listed|free|how-to|start)(?:[/_.-]|$)', re.I)
NOT_PROFILE = re.compile(r'/(?:add|submit|create|new|register|login|signup|sign-up|claim|search|page|categor\w*|category|tag|terms|privacy|about|contact|pricing|plans?|faq|help|blog|news)(?:[/?._-]|$)', re.I)
SEARCH_FIELD = re.compile(r'business|company|what|keyword|supplier|service|looking for|find|near|location|city|where', re.I)


def example_listing(pages, domain):
    """A published profile on the same site, as evidence that it lists real businesses."""
    found = []
    for page in pages:
        root = domain(page.url)
        for target, tag in page.links():
            path = urlsplit(target).path
            if PROFILE_PATH.search(path) and not NOT_PROFILE.search(path) and target not in found and domain(target) == root:
                found.append(target)
    # Deeper pages are more often a single business than a category.
    found.sort(key=lambda url: (bool(CATEGORY_PATH.search(url)), -urlsplit(url).path.count('/')))
    return found


def directory_signals(pages, domain):
    """List the independent signs that the site publishes a directory of businesses."""
    signals = {}
    headings = ' '.join(f'{page.identity} {page.description}' for page in pages if not page.article)
    if match := DIRECTORY.search(headings):
        signals['name'] = f'Describes itself as "{clean(match.group(), 40)}"'
    elif MEMBER_BODY.search(headings):
        signals['name'] = 'Membership organisation'
    examples = example_listing(pages, domain)
    if len(examples) >= 3:
        signals['profiles'] = f'Links to {len(examples)} business pages'
    categories = {urlsplit(target).path for page in pages for target, _ in page.links() if CATEGORY_PATH.search(urlsplit(target).path)}
    if len(categories) >= 5:
        signals['categories'] = f'Has {len(categories)} category or location pages'
    if any({'localbusiness', 'itemlist', 'store'} & page.types for page in pages):
        signals['data'] = 'Marks up businesses in its page data'
    for page in pages:
        if any(re.search('search|text', field.get('type') or 'text', re.I) and SEARCH_FIELD.search(
                f"{field.get('placeholder', '')} {field.get('aria-label', '')}") for field in page.soup.select('form input')[:30]):
            signals['search'] = 'Has a business search'
            break
    return signals, examples


FORMATION = re.compile(
    r'\b(?:(?:company|business) (?:formation|incorporation|set ?up)|trade licen[cs]e|incorporat(?:e|ion) (?:your|a|services)|start (?:a|your) (?:company|business) in'
    r'|(?:llc|gst|vat|tax|ein|trademark|msme|udyam) registration|register (?:a|your) (?:new )?(?:company|business) (?:with|name)|(?:company|business) registration (?:in|services?|online)|registrar of companies|companies house|business licen[cs]e'
    r'|mainland|free ?zone company)\b', re.I)
BUSINESS_SALE = re.compile(r'\b(?:business(?:es)? for sale|(?:buy|sell) (?:a|your) business|mergers? (?:and|&) acquisitions?|invest in (?:a )?business(?:es)?)\b', re.I)
PRESS_RELEASE = re.compile(r'\b(?:press release (?:distribution|services?|wire)|newswire|releasewire)\b', re.I)
TEST_HOST = re.compile(r'(?:^|\.)(?:dev|staging|stage|test|demo|sandbox|uat)\d*\.[\w-]+\.')
PROCUREMENT = re.compile(r'\b(?:e-?tenders?|tenders?|e-?procurement|procurement|vendor (?:registration|portal|management)|supplier portal|supplier registration portal|bidders?)\b', re.I)
PARKED = re.compile(r'\b(?:(?:this )?domain (?:name )?(?:is|may be) (?:for sale|available)|buy this domain|domain parking|parked (?:free|domain)'
                    r'|this (?:web)?site is (?:coming soon|under construction)|website coming soon|account (?:has been )?suspended|index of /|welcome to nginx|sedoparking|hugedomains)\b', re.I)
CLOSED = re.compile(r'\b(?:(?:not|no longer) accept(?:ing)? (?:new )?(?:listings?|submissions?|businesses|guest posts?|members|contributions?)|(?:submissions?|registrations?|listings?) (?:are|is) (?:currently |now |temporarily )?(?:closed|paused)'
                    r'|(?:has|have) (?:been )?(?:shut|closed) down|(?:directory|site|service) (?:has been |is )?(?:discontinued|retired|closed))\b', re.I)
YEAR = re.compile(r'(?:©|&copy;|copyright)[^.\d]{0,40}(?:(?:19|20)\d\d\s*[-–—]\s*)?((?:19|20)\d\d)', re.I)
RECENT = re.compile(rf'\b(?:{date.today().year}|{date.today().year - 1})\b')


def activity(pages):
    """Return a problem that rules the site out, plus softer signs of neglect."""
    text = ' '.join(page.text for page in pages)
    headings = ' '.join(page.headings for page in pages)
    if PARKED.search(headings) or len(text) < 3000 and PARKED.search(text):
        return 'The domain is parked or the site is offline.', ''
    if match := CLOSED.search(text):
        return f'The publisher says: "{clean(text[max(0, match.start() - 40):match.end() + 20], 140)}"', ''
    years = [int(year) for year in YEAR.findall(text)]
    if years and max(years) <= date.today().year - 4 and not RECENT.search(text):
        return '', f'The newest date on the pages read is {max(years)}, so the site may be abandoned.'
    return '', ''


# Specialised directories. `whole` marks one that takes the entire industry; others need a closer match.
SECTORS = [
    ('healthcare providers', r'doctors?|physicians?|medical|clinics?|hospitals?|health ?care|healthcare', 'Healthcare', True),
    ('dentists', r'dentists?|dental', 'Healthcare', False),
    ('therapists', r'therapists?|counsell?ors?|psycholog\w+|psychiatr\w+', 'Healthcare', False),
    ('lawyers', r'lawyers?|attorneys?|law firms?|solicitors?|legal', 'Legal', True),
    ('real estate', r'real ?estate|realtors?|propert(?:y|ies)|estate agents?', 'Real Estate', True),
    ('hotels and travel', r'hotels?|travel|tourism|tour operators?|holiday rentals?|resorts?', 'Travel', True),
    ('schools and education', r'schools?|universit(?:y|ies)|colleges?|tutors?|courses?|e-?learning|education', 'Education', True),
    ('software and startups', r'software|saas|startups?|apps?|ai tools?|tech(?:nology)? compan(?:y|ies)|it companies', 'Technology', True),
    ('marketing agencies', r'marketing agenc(?:y|ies)|digital agenc(?:y|ies)|seo (?:agenc(?:y|ies)|companies)|ad(?:vertising)? agenc(?:y|ies)|web design(?:ers)?', 'Marketing', True),
    ('financial services', r'financial advis[eo]rs?|accountants?|bookkeepers?|fintech|insurance|banks?|investors?', 'Finance', True),
    ('manufacturers', r'manufacturers?|manufacturing|industrial|industrial suppliers?|factories', 'Manufacturing', True),
    ('fashion and shops', r'fashion|clothing|boutiques?|apparel|shopping|shopify|stores directory', 'Retail', True),
    ('rubber', r'rubber', 'Manufacturing', False), ('plastics', r'plastics?|polymers?', 'Manufacturing', False),
    ('chemicals', r'chemicals?', 'Manufacturing', False), ('textiles', r'textiles?|garments?|fabrics?', 'Manufacturing', False),
    ('metals', r'steel|metals?|foundr(?:y|ies)|castings?', 'Manufacturing', False), ('packaging', r'packaging', 'Manufacturing', False),
    ('machine shops', r'machine shops?|cnc|machining', 'Manufacturing', False),
    ('electronics', r'electronics|semiconductors?', 'Manufacturing', False),
    ('food producers', r'food (?:manufacturers?|suppliers?|producers?)|food and beverage|fmcg', 'Manufacturing', False),
    ('shipping and logistics', r'shipping|freight|logistics|maritime|marine|cargo|forwarders?|movers|trucking', '', False),
    ('construction', r'construction|builders?|contractors?|architects?|building materials', '', False),
    ('home services', r'plumbers?|electricians?|handym[ae]n|roofers?|cleaners?|home services|tradesm[ae]n', '', False),
    ('oil, gas and energy', r'oil (?:and|&) gas|petroleum|energy|solar|renewables?', '', False),
    ('weddings and events', r'weddings?|bridal|event planners?|events?', '', False),
    ('restaurants', r'restaurants?|cafes?|dining|food delivery|recipes?', '', False),
    ('vehicles', r'automotive|cars?|auto (?:repair|parts|dealers?)|motorcycles?|garages', '', False),
    ('jobs', r'jobs?|careers?|recruit(?:ers?|ment)|freelancers?', '', False),
    ('beauty and fitness', r'salons?|spas?|beauty|fitness|gyms?|yoga', '', False),
    ('pets', r'pets?|veterinar\w+|vets?', '', False), ('photographers', r'photograph\w+', '', False),
    ('farming', r'agricultur\w+|farms?|farmers?', '', False), ('charities', r'charit(?:y|ies)|non-?profits?|ngos?', '', False),
    ('faith communities', r'church(?:es)?|christian|muslim|halal|kosher|jewish', '', False),
    ('security', r'security companies|cyber ?security', '', False), ('mining', r'mining', '', False),
    ('aviation', r'aviation|aerospace|airlines?', '', False), ('printing', r'printing|printers', '', False),
    ('furniture', r'furniture|(?:home )?furnishings?|interior design\w*', '', False), ('toys and children', r'toys?|kids|child ?care|nurser(?:y|ies)', '', False),
    ('art and music', r'artists?|galler(?:y|ies)|musicians?|crafts?', '', False), ('water', r'water treatment|pumps?', '', False),
    ('businesses with a particular kind of owner', r'patriot[- ]owned|women[- ]owned|minority[- ]owned|black[- ]owned|veteran[- ]owned|lgbt\w*', '', False),
]
SECTORS = [(name, re.compile(rf'(?<!\w)(?:{terms})(?!\w)', re.I), industry, whole) for name, terms, industry, whole in SECTORS]
ONLY = re.compile(r'\b(?:(?:exclusively|only|solely|strictly) (?:for|accepts?|lists?|open to)\s+([^.!?]{3,70})|for\s+([^.!?]{3,50}?)\s+only\b)', re.I)
HOST_SECTORS = {'rubber': 'rubber', 'shipping': 'shipping and logistics', 'freight': 'shipping and logistics', 'logistic': 'shipping and logistics',
                'dentist': 'dentists', 'dental': 'dentists', 'lawyer': 'lawyers', 'attorney': 'lawyers', 'legal': 'lawyers', 'doctor': 'healthcare providers',
                'realestate': 'real estate', 'propert': 'real estate', 'wedding': 'weddings and events', 'hotel': 'hotels and travel', 'travel': 'hotels and travel',
                'plastic': 'plastics', 'chemical': 'chemicals', 'textile': 'textiles', 'restaurant': 'restaurants', 'construct': 'construction',
                'software': 'software and startups', 'saas': 'software and startups', 'startup': 'software and startups', 'manufactur': 'manufacturers'}


DIRECTORY_WORD = r'(?:director(?:y|ies)|listings?|compan(?:y|ies)|business(?:es)?|marketplace|portal|suppliers?|database|yellow pages)'
GENERIC_NAME = re.compile(r'\b(?:(?:business|company|companies|local|online|free|b2b|trade|city|web) (?:director(?:y|ies)|listings?)|yellow ?pages|local businesses)\b', re.I)


def sector_focus(page, broad):
    """Name the sectors a directory restricts itself to, from its own title, headings and address."""
    if match := ONLY.search(page.text):
        limited = next(filter(None, match.groups()))
        found = [sector for sector in SECTORS if sector[1].search(limited)]
        if found:
            return found
    if broad.search(page.text):
        return []
    headline = f'{page.title} | {page.h1} | {page.site_name}'
    found = [sector for sector in SECTORS if sector[1].search(headline)]
    label = page.host.rsplit('.', 1)[0].replace('-', '')
    named = [sector for stem, name in HOST_SECTORS.items() if stem in label for sector in SECTORS if sector[0] == name]
    # A title that names many sectors belongs to a general directory.
    if len(found) >= 4:
        return named
    if GENERIC_NAME.search(headline):
        # "Rubber business directory" is limited to rubber. "Business directory, events and jobs" is not limited to jobs.
        found = [sector for sector in found if re.search(sector[1].pattern + r'(?:[ -]+\w+){0,2}[ -]+' + DIRECTORY_WORD, headline, re.I)]
    return found + [sector for sector in named if sector not in found]


def sector_match(sectors, brief):
    """Return (fits, reason). `None` means the fit needs a person to decide."""
    if not sectors:
        return True, ''
    names = ' and '.join(dict.fromkeys(name for name, *_ in sectors[:2]))
    vocabulary = brief.vocabulary()
    for name, terms, industry, whole in sectors:
        if terms.search(' '.join(brief.specific())) or whole and industry in brief.industries:
            return True, f'Specialises in {name}'
    for name, terms, industry, whole in sectors:
        if industry in brief.industries and not brief.specific():
            return None, f'Limited to {name}. Check that this fits.'
        if terms.search(vocabulary) and GENERAL not in brief.industries:
            return True, f'Specialises in {name}'
    return False, f'Limited to {names}, which does not match this search.'


def named_specialism(page):
    """A submission page such as "Join our home furnishings business directory" shows a limit the homepage may not."""
    headline = f'{page.title} | {page.h1}'
    return [sector for sector in SECTORS if re.search(sector[1].pattern + r' (?:business |company |trade )?director(?:y|ies)\b', headline, re.I)]


def is_profile(path):
    """A deep listing path with no submission wording is one business's page."""
    return bool(PROFILE_PATH.search(path) and path.strip('/').count('/') >= 3 and not LISTING_VERB.search(path))


CONTACT = re.compile(r'[\w.+-]{1,60}@[\w-]{2,60}(?:\.[\w-]{2,20}){1,3}')
MEMBERSHIP = re.compile(r'\b(?:members only|must be (?:a )?(?:paid[- ]up )?members?|membership (?:is )?required|exclusive(?:ly)? (?:to|for) (?:our )?members'
                        r'|listing (?:is )?(?:included|free) (?:with|for) (?:membership|members)|membership (?:fees?|dues)|member benefits)\b', re.I)
INVITATION = re.compile(r'\b(?:by invitation(?: only)?|invite[- ]only|invitation[- ]only|(?:request|need) an invit(?:e|ation))\b', re.I)
APPROVAL = re.compile(r'[^.!?]{0,80}\b(?:subject to (?:approval|review)|reviewed? (?:before|by our|within)|(?:manual|editorial|admin) (?:review|approval)|will be (?:reviewed|approved|verified)'
                      r'|approval (?:process|takes)|within \d+[- ](?:\d+ )?(?:hours|days|business days))\b[^.!?]{0,80}', re.I)
ELIGIBILITY = re.compile(r'[^.!?]{0,60}\b(?:(?:must|should) (?:be|have) (?:a |an )?(?:registered|legal|physical|valid|licen[cs]ed)|eligib(?:le|ility)|only accept|we accept|requirements?:|trade licen[cs]e (?:is )?required)\b[^.!?]{0,120}', re.I)
FREE_LIMIT = re.compile(r'[^.!?]{0,60}\b(?:free (?:listing |plan |basic |for )[^.!?]{0,40}(?:up to|only|limited|maximum|includes?)|free for (?:the first |one |a |1 |\d+ )(?:year|month|\d+ months?|days?)'
                        r'|valid for (?:one|1|\d+) (?:years?|months?|days))\b[^.!?]{0,80}', re.I)


def statement(pattern, *texts):
    for text in texts:
        if match := pattern.search(text):
            start = match.start()
            # A length limit can cut into a word. Start at the next whole one.
            if start and re.match(r'\w', text[start]) and re.match(r'\w', text[start - 1]):
                start += re.match(r'\w*\W*', text[start:]).end()
            return clean(text[start:match.end()], 240)
    return ''


ABOUT_POSTING = re.compile(
    r'\b(?:\d{2,}\+? .{0,40}(?:sites|blogs|websites|opportunities)|(?:list|benefits|importance|power|future) of|what (?:is|are)|how (?:to|do|does|we|i)\b|why (?:you|guest)|guide to|ultimate|complete guide'
    r'|(?:best|top) .{0,50}(?:sites|blogs|websites|services|tools|practices)|tips|strateg(?:y|ies)|tutorial|explained|case study|vs\.?|examples?|templates?|mistakes|statistics'
    r'|guest post(?:ing)? (?:services?|packages?|agency|marketplace|outreach|sites?|opportunities)|buy guest|link building)\b', re.I)
INVITES = re.compile(
    r'\b(?:write for (?:us|our)|(?:our|the) (?:guest (?:post(?:ing)?|author|blog(?:ging)?)|contributor|submission|editorial|writers?.?) guidelines'
    r'|(?:submit|send|pitch|email) (?:us |your |a |an )(?:guest |blog |article |original )?(?:posts?|articles?|pitch(?:es)?|ideas?|drafts?|submissions?|proposals?|stor(?:y|ies))'
    r'|we(?:.re| are)? (?:always |currently |now )?(?:accept(?:ing)?|welcom(?:e|ing)|look(?:ing)? for|open to|invit(?:e|ing)) .{0,40}(?:guest|contribut|writers?|articles?|posts?|submissions?|pitches|authors?)'
    r'|become a (?:contributor|guest (?:author|writer|blogger))|contribute to (?:our|the) (?:blog|site|magazine|publication))\b', re.I)
OWN_VOICE = re.compile(r'\b(?:our (?:blog|site|website|readers|audience|editors?|editorial|team|guidelines|publication|magazine|community)|we (?:accept|publish|welcome|review|reserve|only|do not|don.t|will|are looking|prefer|edit))\b', re.I)
SERVICE_SELLER = re.compile(r'\b(?:guest post(?:ing)? (?:services?|packages?|marketplace|agency)|buy (?:guest posts?|backlinks?)|blogger outreach (?:service|agency)|link building (?:service|agency|packages?))\b', re.I)


def editorial_problem(page):
    """Explain why a page is about contributing rather than an invitation to contribute, or return ''."""
    invites = INVITES.search(page.text) or INVITES.search(page.headings)
    route = re.search(r'write[-_]?for|guest[-_]?(?:post|author|blog)|contribut|submi|guidelines|pitch', page.path, re.I)
    if SERVICE_SELLER.search(page.headings):
        return 'This page sells guest posting services.'
    if re.match(r'\d+ (?:\w+ ){0,3}guest post', page.title, re.I):
        return 'This is an article or list about guest posting, not a publisher asking for contributions.'
    if re.search(r'/(?:how|why|what|when)-[^/]+/?$', page.path, re.I):
        return 'This is a blog article, not a contributor page.'
    topic = ABOUT_POSTING.search(page.headings)
    if topic and not re.search(r'\bwrite for (?:us|our)\b|guest post(?:ing)? guidelines|contributor guidelines|submission guidelines', page.headings, re.I):
        return 'This is an article or list about guest posting, not a publisher asking for contributions.'
    if page.article and not route:
        return 'This is a blog article, not a contributor page.'
    if not invites or not OWN_VOICE.search(page.text):
        return 'The page does not invite outside contributors to its own site.'
    return ''

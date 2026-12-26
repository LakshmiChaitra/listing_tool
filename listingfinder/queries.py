"""Plan varied searches from the brief, and new ones as a run learns what works."""
import re
from collections import Counter
from dataclasses import dataclass

from listingfinder.brief import TERMS
from listingfinder.categories import BACKLINKS, CATEGORIES, COMPETITORS
from listingfinder.engine import CITIES, CITY_REGIONS, GLOBAL_SUBMISSION_TYPES, SUBMISSION_TYPES, UAE, country_of, is_local

TOPICS_PER_TEMPLATE = 4
FILLER = {'add', 'your', 'a', 'the', 'and', 'in', 'of', 'for', 'to', 'list', 'submit', 'free', 'online', 'site', 'website',
          'register', 'create', 'business', 'company', 'directory', 'listing', 'join'}


@dataclass
class Query:
    text: str
    region: str
    family: str
    base: float
    page: int = 1
    retried: bool = False
    wave: int = 0
    subject: str = ''   # the business a competitor query looks for


def search_market(region):
    if region == 'Global':
        return 'worldwide'
    if region in CITY_REGIONS:
        city, qualifier = region.split(', ', 1)
        area = qualifier.replace('USA', 'United States') if region.endswith(', USA') else 'UAE'
        return f'"{city}" {area}'
    if is_local(region):
        place, _, area = region.partition(', ')
        return f'"{place}" {area.replace("USA", "United States")}'
    return {'USA': 'United States', UAE: 'UAE'}.get(region, region)


def tokens(text):
    """Meaningful words of a query, so rewordings of one search can be recognised."""
    plain = re.sub(r'[^\w\s.]', ' ', text.casefold())
    return {re.sub(r'(?:ies|es|s|y)$', '', word) for word in plain.split()}


def too_similar(text, planned):
    """Compare whole wordings. Quoted phrases search differently, so they are kept apart."""
    mine, quoted = tokens(text), '"' in re.sub(r'^"[^"]+"', '', text)
    for other in planned:
        theirs = tokens(other)
        if quoted != ('"' in re.sub(r'^"[^"]+"', '', other)):
            continue
        if len(mine & theirs) / max(1, len(mine | theirs)) >= 0.8:
            return True
        # Two queries that differ only in filler words return the same pages.
        if mine - FILLER and mine - FILLER == theirs - FILLER and len(mine ^ theirs) <= 2:
            return True
    return False


def fill(template, brief, region, topic='', body=''):
    text = template.format(place='' if region == 'Global' and '"' in template else search_market(region), topic=topic, body=body)
    return re.sub(r'\b(\w+)( \1\b)+', r'\1', ' '.join(text.split()), flags=re.I)


def category_pairs(brief, region):
    """Pairs of family, wording and priority for one location."""
    category = CATEGORIES[brief.category]
    topics = brief.topics() or ([] if brief.category in ('general', 'citations') else [{
        'associations': 'business', 'chambers': 'industry', 'professional': 'business', 'marketplaces': 'products'}.get(brief.category, 'business')])
    bodies = brief.bodies() or ['trade association']
    for position, (family, template) in enumerate(category.templates):
        priority = 10 - position * 0.35
        if '{topic}' in template:
            for index, topic in enumerate(topics[:TOPICS_PER_TEMPLATE * 2]):
                yield family, fill(template, brief, region, topic, bodies[index % len(bodies)]), priority - index * 0.7
        elif '{body}' in template:
            for index, body in enumerate(bodies[:3]):
                yield family, fill(template, brief, region, body=body), priority - index * 0.7
        else:
            yield family, fill(template, brief, region), priority
    country = country_of(region)
    if brief.submission_type == 'Business Listing' and category.templates:
        local = TERMS['local_language'].get(country, ())
        if brief.languages and 'local' not in brief.languages:
            local = ()
        city = region.split(', ', 1)[0]
        name = CITIES[UAE][city][0] if country == UAE and city in CITIES[UAE] else ''
        for index, template in enumerate(local):
            yield 'local language', ' '.join(template.format(local=name, topic=(topics or [''])[0]).split()), 8.4 - index
        if region == 'Global':
            yield 'directory', 'international business directory free listing choose your country', 9.2
            yield 'directory', 'worldwide business directory add a company in multiple countries', 8.6
        if is_local(region):
            area = search_market(country)
            topic = (topics or ['local'])[0]
            yield 'national', f'{area} business directory add your business all cities', 8.2
            yield 'national', f'{area} {topic} directory register business', 7.4
        elif country in ('India', UAE, 'Qatar'):
            suffix = {'India': '.in', UAE: '.ae', 'Qatar': '.qa'}[country]
            yield 'country sites', f'site:{suffix} add your business directory', 7.8


def content_pairs(brief, region):
    market = '' if region == 'Global' else search_market(region)
    topics = brief.topics() or ['']
    terms = SUBMISSION_TYPES[brief.submission_type].split('|')
    name = brief.submission_type.lower()

    def query(*parts):
        return ' '.join(filter(None, parts))
    first = topics[0]
    yield 'type', query(market, first, terms[0], 'free'), 10
    yield 'type', query(market, first, terms[-1], terms[1]), 9.6
    yield 'guidelines', query(market, terms[1], 'submission guidelines'), 9.2
    yield 'roundup', query('free', name, 'sites list', market), 8.8
    yield 'roundup', query('top', first, name, 'websites', market), 8.0
    for index, term in enumerate(terms):
        yield 'type', query(market, term, 'free'), 8.4 - index * 0.4
        yield 'wording', query(f'"{term}"', first, market), 7.6 - index * 0.4
    if brief.submission_type == 'Guest Posting':
        extra = ('"contributor guidelines"', '"become a contributor"', '"submit a guest post"', '"guest post guidelines"',
                 'intitle:"write for us"', '"we accept guest posts"', '"pitch us" blog contributors')
        for index, wording in enumerate(extra):
            for place, topic in enumerate(topics[:3]):
                yield 'guidelines', query(wording, topic, market), 9.4 - index * 0.5 - place * 0.6
    for index, topic in enumerate(topics[1:6]):
        yield 'industry', query(market, topic, terms[0]), 7.8 - index * 0.4
        yield 'industry', query(topic, terms[-1], 'website', market), 6.6 - index * 0.4


def presence_queries(brief):
    """Look for public profiles and mentions of each competitor, and of the client itself."""
    home = brief.regions[0]
    places = [search_market(region) for region in brief.regions if region != 'Global'][:2] or ['']
    names = [(item['name'] or item['domain'], item['domain']) for item in brief.competitors]
    for position, (name, site) in enumerate(names):
        without = f' -site:{site}' if site else ''
        wordings = [f'"{name}" business directory profile{without}', f'"{name}" company listing{without}',
                    *(f'"{name}" {place} reviews address phone{without}' for place in places),
                    f'"{name}" supplier OR member directory{without}']
        if site:
            wordings.append(f'"{site}" -site:{site}')
        if brief.category in (COMPETITORS, BACKLINKS):
            wordings += [f'"{name}" association member{without}', f'"{name}" marketplace seller profile{without}',
                         f'"{name}" partner OR featured OR interview{without}']
        for index, text in enumerate(wordings):
            yield Query(' '.join(text.split()), home, 'competitor', 11 - index * 0.5 - position * 0.2, subject=name)
    if brief.business_name:
        for index, text in enumerate((f'"{brief.business_name}" business directory profile {places[0]}',
                                      f'"{brief.business_name}" company listing')):
            yield Query(' '.join(text.split()), home, 'own listings', 9 - index, subject=brief.business_name)


def plan_queries(brief):
    markets = list(brief.regions)
    if brief.submission_type in GLOBAL_SUBMISSION_TYPES and 'Global' not in markets:
        markets.append('Global')
    planned = list(presence_queries(brief))
    drafts = []
    if brief.category != BACKLINKS:
        for place, region in enumerate(markets):
            pairs = category_pairs(brief, region) if brief.submission_type == 'Business Listing' else content_pairs(brief, region)
            drafts += [Query(text, region, family, base - min(place, 5) * 0.05) for family, text, base in pairs]
    drafts.sort(key=lambda query: -query.base)
    return planned + distinct(drafts, [])


def distinct(drafts, existing):
    kept, texts = [], list(existing)
    for query in drafts:
        if not too_similar(query.text, texts):
            texts.append(query.text)
            kept.append(query)
    return kept


def learned_phrases(titles, limit=6):
    """Two- and three-word phrases that several useful directory titles share."""
    counts = Counter()
    for title in titles:
        found = re.findall(r'[a-z][a-z]+', title.casefold())
        phrases = {' '.join(found[start:start + size]) for size in (2, 3) for start in range(len(found) - size + 1)}
        counts.update(phrase for phrase in phrases
                      if re.search(r'director|listing|compan|supplier|manufactur|trade|member|market|yellow|guide', phrase)
                      and not re.search(r'^(?:the|and|of|in|to|your|a|for|add)\b|\b(?:the|and|of|in|to|your|a|for)$', phrase))
    return [phrase for phrase, count in counts.most_common(limit) if count >= 2]


def expand(brief, wave, tried, titles, sites, weak_regions, generic):
    """Plan another wave from gaps and from what already worked."""
    drafts = []

    def add(family, text, region, base):
        drafts.append(Query(' '.join(text.split()), region, family, base, wave=wave))
    regions = weak_regions or brief.regions
    business = brief.submission_type == 'Business Listing'
    topics = brief.topics()
    if not business:
        phrase = SUBMISSION_TYPES[brief.submission_type].split('|')
        for region in regions[:4]:
            market = '' if region == 'Global' else search_market(region)
            for topic in topics[1 + wave * 2:5 + wave * 2] or ['small business', 'startup', 'lifestyle', 'technology'][wave - 1:wave + 2]:
                add('industry', f'{topic} {phrase[wave % len(phrase)]} {market}', region, 6)
        for site in sites[:3]:
            add('similar', f'sites like {site} {phrase[-1]}', regions[0], 5)
        return distinct(drafts, tried)
    for region in regions[:5]:
        market = search_market(region) if region != 'Global' else ''
        places = [place for place in TERMS['places'].get(region, ())
                  if not any(place in other for other in brief.regions)]
        for place in places[(wave - 1) * 4:wave * 4]:
            subject = topics[(wave - 1) % len(topics)] if topics and not generic else 'business'
            add('places', f'{place} {subject} directory add your company', region, 6.5)
        for index, phrase in enumerate(learned_phrases(titles)):
            add('learned', f'{market} {phrase} submit', region, 7 - index * 0.3)
        if generic:
            for index, topic in enumerate(topics[:8]):
                add('industry', f'{topic} companies database {market} submit profile', region, 7.2 - index * 0.2)
        ideas = {1: ('B2B portal register your company', 'entrepreneurs startup directory submit company', 'women OR minority owned business directory join',
                     'free company profile website SEO backlinks'),
                 2: ('trade portal company registration', 'local services marketplace join as a professional', 'business networking community company page',
                     'online city guide add place'),
                 3: ('company database submit data', 'supplier catalogue register', 'expat OR community business directory add')}
        for index, idea in enumerate(ideas.get(wave, ())):
            add('ideas', f'{market} {idea}', region, 6 - index * 0.2)
    for index, site in enumerate(sites[(wave - 1) * 3:wave * 3]):
        add('similar', f'directories like {site}', regions[0], 6 - index * 0.2)
    return distinct(drafts, tried)

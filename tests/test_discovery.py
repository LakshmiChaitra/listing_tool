import pytest

from listingfinder import public_web
from listingfinder import server
from listingfinder.brief import Brief
from listingfinder.discovery import DiscoveryRun, plan_queries
from listingfinder.settings import Limits
from listingfinder.engine import (BLOCKED, FREE_ONLY, FREE_UPGRADES, GONE, INELIGIBLE, NO_ROUTE, PAID_ONLY, UNCONFIRMED, VERIFIED, assess)
from fake_web import FORM, WORLD, FakeSearch, listing_page
from listingfinder.regional_search import roundup_links
from listingfinder.search_provider import OK, SearchPage

URL = 'https://directory.com/add-business'
DUBAI = 'Dubai, United Arab Emirates'


def check(web, page, regions=('Global',), category='General Business', kind='Business Listing', url=URL):
    web.pages[url] = page
    public_web.recent_pages.clear()
    return assess(url, regions, category, kind)


def make_run(**options):
    details = {name: options.pop(name) for name in list(options) if name in Brief.__dataclass_fields__}
    values = dict(limits=Limits(50, 100, 900, 900), listing_key=server.listing_key, providers=[])
    return DiscoveryRun(Brief(**{'regions': ['Global']} | details), **values | options)


# Query planning
def test_queries_cover_distinct_families_and_places():
    planned = plan_queries(Brief([DUBAI], industries=['Retail']))
    texts = [query.text for query in planned]
    assert len(set(map(str.casefold, texts))) == len(texts) >= 18
    assert {'directory', 'industry', 'local language', 'national', 'roundup', 'yellow pages'} <= {q.family for q in planned}
    assert any('fashion' in text for text in texts) and any('دبي' in text for text in texts)
    assert all('Dubai' in q.text for q in planned if q.family == 'directory')


def test_content_queries_use_the_selected_type_and_add_worldwide_terms():
    planned = plan_queries(Brief(['India'], 'PDF Submission', industries=['Education']))
    assert all('pdf' in q.text.lower() for q in planned if q.family == 'type')
    assert {q.region for q in planned} == {'India', 'Global'}


# Pagination
def page_of(*names, more=True):
    return SearchPage([{'href': f'https://{name}.com/add-business', 'title': 'Business directory', 'body': ''} for name in names], OK, more)


def test_productive_queries_get_another_page_and_repeats_stop():
    run, provider = make_run(), FakeSearch()
    query = run.next_query()
    run.queries.clear()
    run.take_search(query, provider, page_of('one', 'two', 'three'))
    assert [q.page for q in run.queries] == [2]
    second = run.next_query()
    run.take_search(second, provider, page_of('one', 'two', 'three'))
    assert run.queries == [] and len(run.queue) == 3


def test_productive_family_is_preferred():
    run = make_run()
    run.family_calls.update({'directory': 2, 'roundup': 2})
    run.family_new.update({'directory': 0, 'roundup': 20})
    assert run.next_query().family == 'roundup'


def test_same_page_and_tracking_variants_are_queued_once():
    run = make_run()
    for url in ('https://www.one.com/add-business/', 'http://one.com/add-business?utm_source=x', 'https://one.com/add-business'):
        run.enqueue(url, 'Global', 'test', 1)
    assert len(run.queue) == 1


def test_roundup_supplies_linked_and_printed_addresses(web, use):
    use()
    web.pages['https://blog.com/top-50-business-listing-sites'] = (
        '<main><h2>Sites</h2><ul><li><a href="https://alpha.com/">Alpha</a></li><li>beta.com</li>'
        '<li><a href="https://facebook.com/x">Facebook</a></li></ul></main>')
    links = roundup_links('https://blog.com/top-50-business-listing-sites', set())
    assert {server.domain(link) for link in links} == {'alpha.com', 'beta.com'}


# Price evidence
@pytest.mark.parametrize('extra, outcome, price', [
    ('Free business listing.', VERIFIED, FREE_ONLY),
    ('Free business listing. Premium listing from $20.', VERIFIED, FREE_UPGRADES),
    ('Free listing trial for 30 days.', UNCONFIRMED, 'Unknown'),
    ('List your company FREE.', VERIFIED, FREE_ONLY),
    ("Add your business today. It's free.", VERIFIED, FREE_ONLY),
    ('List your business free trial.', UNCONFIRMED, 'Unknown'),
    ('No Ad-Free Listing Page.', UNCONFIRMED, 'Unknown'),
    ('Partner site: Free Classified Ads for business.', UNCONFIRMED, 'Unknown'),
    ('Create a free account.', UNCONFIRMED, 'Unknown'),
    ('No free listings.', PAID_ONLY, 'Paid'),
    ('Paid membership required.', PAID_ONLY, 'Membership required'),
    ('Business listing fee $49.', PAID_ONLY, 'Paid'),
    ('Free business listing. Payment required to publish.', UNCONFIRMED, 'Unknown'),
    ('', UNCONFIRMED, 'Unknown'),
])
def test_price_status_follows_publisher_wording(web, use, extra, outcome, price):
    use()
    checked = check(web, listing_page(extra))
    assert (checked['outcome'], checked['pricing']) == (outcome, price), checked['reason']


def test_free_terms_can_come_from_the_pricing_page(web, use):
    use()
    web.pages['https://directory.com/plans'] = '<p>Basic listing is free. Featured listing $30.</p>'
    checked = check(web, listing_page('<a href="/plans">Pricing</a>'))
    assert checked['outcome'] == VERIFIED and checked['evidence'] == 'https://directory.com/plans'
    assert checked['pricing'] == FREE_UPGRADES


# Eligibility
@pytest.mark.parametrize('heading, region, served', [
    ('Dubai business directory', DUBAI, True),
    ('UAE business directory', DUBAI, True),
    ('Sharjah business directory UAE', DUBAI, False),
    ('Texas business directory USA', 'Los Angeles, California, USA', False),
    ('United States business directory', 'Los Angeles, California, USA', True),
    ('Canada business directory', 'India', False),
    ('Hyderabad business directory India', 'Hyderabad, Telangana, India', True),
    ('Hyderabad business directory Pakistan', 'Hyderabad, Telangana, India', False),
    ('Mumbai business directory India', 'Hyderabad, Telangana, India', False),
    ('India business directory', 'Hyderabad, Telangana, India', True),
])
def test_location_evidence(web, use, heading, region, served):
    use()
    checked = check(web, listing_page(heading=heading, place='All industries welcome.'), (region,))
    assert (checked['outcome'] == VERIFIED) is served, checked['reason']


def test_one_publisher_keeps_every_location_it_serves(web, use):
    use()
    row = check(web, listing_page(heading='Business directory', place='Businesses in India and Qatar, all industries. India, India, Qatar, Qatar.'), ('India', 'Qatar', 'Germany'))['row']
    assert row['Locations served'] == ['India', 'Qatar']


def test_industry_must_fit(web, use):
    use()
    page = listing_page(place='Dentists worldwide. For medical clinics only.')
    assert check(web, page, category='Healthcare')['outcome'] == VERIFIED
    assert check(web, page, category='Legal')['outcome'] == INELIGIBLE


@pytest.mark.parametrize('page, outcome', [(403, BLOCKED), (429, BLOCKED), (404, GONE), ('<p>News</p>', NO_ROUTE)])
def test_unusable_pages_keep_their_reason(web, use, page, outcome):
    use()
    assert check(web, page)['outcome'] == outcome


def test_a_single_country_directory_is_not_worldwide(web, use):
    use()
    assert check(web, listing_page(heading='India business directory'))['outcome'] == UNCONFIRMED
    assert check(web, listing_page(heading='Business directory'), url='https://freelistingindia.com/add-business')['outcome'] == UNCONFIRMED


def test_a_passing_country_mention_is_not_coverage(web, use):
    use()
    page = listing_page(heading='Business directory', place='All industries. Our team is in India.')
    assert check(web, page, ('India',))['outcome'] == UNCONFIRMED
    page = listing_page(heading='UAE business directory', place='All industries. India, India, India.')
    assert check(web, page, ('India',))['outcome'] == INELIGIBLE


def test_explicit_links_count_whatever_their_path_and_unreadable_forms_need_review(web, use):
    use()
    home = f'<title>Business directory</title><p>{WORLD} Free business listing.</p><a href="/x9">List your practice</a>'
    web.pages['https://directory.com/x9'] = FORM
    assert check(web, home, url='https://directory.com/')['row']['Submission URL'] == 'https://directory.com/x9'
    web.pages['https://directory.com/x9'] = '<div id="app"></div>'
    assert check(web, home, url='https://directory.com/')['outcome'] == UNCONFIRMED


def test_robots_rules_are_respected(web, use):
    use()
    web.pages['https://directory.com/robots.txt'] = 'User-agent: *\nDisallow: /add-business'
    assert check(web, listing_page())['outcome'] == BLOCKED
    assert URL not in web.reads


def test_guest_post_guidelines_with_an_email_count_only_when_free(web, use):
    use()
    guide = '<title>Write for us</title><h1>Write for us</h1><p>We accept marketing articles. Email editor@directory.com. {}</p>'
    options = dict(category='Marketing', kind='Guest Posting', url='https://directory.com/write-for-us')
    checked = check(web, guide.format('We do not charge for guest posts.'), **options)
    assert checked['outcome'] == VERIFIED and checked['row']['Submission route'] == 'Email the editors'
    for wording in ('Our hassle-free submission process helps.', 'Get my free guest post template.', 'Includes free hosting.', ''):
        assert check(web, guide.format(wording), **options)['outcome'] == UNCONFIRMED


def test_reviewed_record_states_stay_distinct(web, use):
    use()

    def review(page):
        row = {'Website': 'directory.com', 'Submission URL': URL, 'Search region': 'Global', 'Status': '', 'Checked on': '2026-12-01',
               'Verification': 'Previously verified', 'Pricing status': 'Free'}
        run = make_run(reviewed=[row])
        candidate = run.next_candidate()
        run.take_check(candidate, check(web, page))
        return (run.rows() + run.rejected_rows())[0]['Verification'], run.count(), run.pending_total()
    assert review(listing_page()) == ('Live verified', 1, 0)
    assert review('<p>Loading</p>') == ('Previously verified', 0, 0)
    assert review(403) == ('Previously verified', 0, 0)
    assert review(listing_page('Paid membership required.')) == ('Rejected', 0, 0)
    assert review(404) == ('Rejected', 0, 0)

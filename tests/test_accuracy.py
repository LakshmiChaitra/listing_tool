"""Mistakes found on 2026-12-28 by opening 25 live-verified pages by hand. The pages here are short, made-up copies of what each site showed."""
import pytest
from bs4 import BeautifulSoup

from listingfinder import page_facts, public_web
from listingfinder.brief import Brief
from listingfinder.discovery import DiscoveryRun
from listingfinder.engine import BLOCKED, INELIGIBLE, UNCONFIRMED, VERIFIED, ACCOUNT_PAGE, assess, category_limit
from listingfinder.queries import Query
from listingfinder.regional_search import roundup_links
from listingfinder import server

HOME = ('<title>India Business Directory</title><h1>Find businesses in India</h1><p>Free business listing for all industries across India. India India.</p>'
        '<a href="/company/one-ltd">One</a><a href="/company/two-ltd">Two</a><a href="/company/three-ltd">Three</a>')
SEARCH = '<form><input type="search" placeholder="Category or business name"><input name="location" placeholder="City or locality"><button>Go</button></form>'
SIGNUP = '<title>Create an account</title><form><input name="email" type="email"><input name="password" type="password"><button>Create account</button></form>'
LISTING = '<title>Add your business</title><form><input name="company_name"><input name="phone"><input name="website"><button>Submit</button></form>'


def check(web, path, pages, home=HOME):
    root = 'https://directory.in'
    web.pages[root + '/'] = home
    web.pages.update({root + address: page for address, page in pages.items()})
    public_web.recent_pages.clear()
    return assess(root + path, ['India'], Brief(['India'], industries=['Manufacturing'], pricing='free'))


def test_a_search_box_is_not_a_listing_form(web, use):
    use()
    found = check(web, '/claim-a-listing', {'/claim-a-listing': '<title>Manage & Claim a Listing</title><h1>Manage & Claim a Listing</h1>' + SEARCH})
    assert found['outcome'] == UNCONFIRMED and 'no form or sign-up page' in found['reason']


def test_a_landing_page_leads_to_the_real_form(web, use):
    use()
    found = check(web, '/add-your-business', {
        '/add-your-business': '<title>Add Your Business</title><h1>Add your business</h1><form></form><a href="/accounts/create-listing">Create Your Free Listing Now</a>',
        '/accounts/create-listing': '<title>Create An Account</title><form><p>Create an account</p><input name="user_email" type="email"><input name="login_name"><button>Next</button></form>'})
    assert found['outcome'] == VERIFIED and found['url'].endswith('/accounts/create-listing')


def test_a_plan_button_is_followed_to_its_form(web, use):
    use()
    found = check(web, '/list.html', {
        '/list.html': '<title>List your business in India</title><h1>List your business</h1><form action="/bizlisting.html" method="post"><button>SIGN UP</button></form>',
        '/bizlisting.html': SIGNUP})
    assert found['outcome'] == VERIFIED and found['url'].endswith('/bizlisting.html') and found['row']['Submission route'] == 'Publisher account needed'


def test_a_guide_with_a_login_popup_is_not_the_submission_page(web, use):
    use()
    path = '/a-complete-guide-to-submit-free-business-listing-directory/'
    guide = '<meta property="og:type" content="article"><title>How Do I List My Business for Free</title><h1>How Do I List My Business</h1><button>Add Listing</button>' + SIGNUP
    found = check(web, '/', {path: guide}, HOME + f'<a href="{path}">Submit business listing</a>')
    assert found['outcome'] != VERIFIED


def test_a_closed_directory_is_not_verified(web, use):
    use()
    found = check(web, '/add-listing/', {'/add-listing/': '<title>Add a Listing</title><h1>Add a listing</h1><p>Free listing submissions are now closed</p>'})
    assert found['outcome'] == INELIGIBLE


def test_a_callback_form_is_not_a_listing_form(web, use):
    use()
    found = check(web, '/list-your-business', {'/list-your-business': '<title>List your business</title><h1>List your business</h1><form>'
                  '<input name="lead_name" placeholder="Your name / business name"><input name="phone"><input name="email"><input name="city"><button>Request callback</button></form>'})
    assert found['outcome'] == UNCONFIRMED and 'callback' in found['reason']


def form(options):
    return BeautifulSoup('<form><input name="company_name"><input name="phone"><input name="pin"><select name="category_id"><option value="">Select a Service</option>'
                         + ''.join(f'<option value="{index}">{name}</option>' for index, name in enumerate(options, 1)) + '</select></form>', 'html.parser')


def test_the_category_list_must_have_room_for_the_industry():
    closed = ['Pest Control', 'Packers and Movers', 'Banquet Hall', 'Hotels and Resorts', 'Bakeries']
    assert category_limit(form(closed), ['Manufacturing']).startswith('Pest Control')
    assert not category_limit(form([*closed, 'Industrial Supplies']), ['Manufacturing'])
    assert not category_limit(form([*closed, 'Other']), ['Manufacturing'])
    assert not category_limit(form(closed), ['General Business'])


@pytest.mark.parametrize('path, expected', [('/account-deletion', False), ('/post-a-project', False), ('/user_registration.php', True), ('/accounts/login', True), ('/login.php', True), ('/my-account/', True)])
def test_the_registration_url_is_an_account_page(path, expected):
    assert bool(ACCOUNT_PAGE.search(path)) == expected


@pytest.mark.parametrize('rules, path, allowed', [
    ('User-agent: *\nAllow: /\nDisallow: /register', '/register', False),
    ('User-agent: *\nDisallow: /cgi-bin/\n\nUser-agent: Googlebot\nAllow: /\n\nUser-agent: *\nDisallow: /user/', '/user/register.php', False),
    ('User-agent: *\nDisallow: /*.php$', '/add.php', False), ('User-agent: *\nDisallow: /*.php$', '/add.php5', True),
    ('User-agent: *\nDisallow: /\nAllow: /add', '/add-business', True), ('User-agent: *\nDisallow:', '/add', True),
    ('User-agent: ListingFinder\nAllow: /\n\nUser-agent: *\nDisallow: /', '/add', True)])
def test_robots_rules_follow_the_standard(rules, path, allowed):
    assert public_web.RobotsRules(rules).can_fetch('ListingFinder', 'https://directory.in' + path) == allowed


def test_a_disallowed_form_is_left_for_a_person(web, use):
    use()
    web.pages['https://directory.in/robots.txt'] = 'User-agent: *\nAllow: /\nDisallow: /register'
    assert check(web, '/register', {'/register': LISTING})['outcome'] == BLOCKED


def test_a_small_table_does_not_hide_a_roundup(web, use):
    use()
    items = ''.join(f'<li><a href="https://site{number}.com/">Site {number}</a></li>' for number in range(30))
    web.pages['https://blog.com/list'] = f'<table><tr><td>DA</td><td>60</td></tr></table><ol>{items}</ol>'
    assert len(roundup_links('https://blog.com/list', set())) == 30


def test_a_directory_with_a_roundup_style_title_is_still_checked():
    run = DiscoveryRun(Brief(['India']), listing_key=server.listing_key, providers=[])
    run.queue.clear()
    hit = {'href': 'https://www.example.in/grow-your-business', 'title': 'Free Business Listing Sites in India | List Your Business on Example.in', 'body': ''}
    run.take_hit(Query('q', 'India', 'directory', 9), hit, 0)
    assert [item.url for item in run.queue] == [hit['href']]


def test_requirements_start_at_a_whole_word():
    text = 'Our services are open to companies, firms or individuals can use the services that are eligible to create binding contracts'
    assert page_facts.statement(page_facts.ELIGIBILITY, text).startswith('firms')

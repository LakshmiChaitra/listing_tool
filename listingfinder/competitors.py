"""Confirm that a public page names a business before calling it a listing or a mention."""
import re

from requests import RequestException

from listingfinder.engine import DIRECTORY_HEADING, domain, fetch_listing
from listingfinder.page_facts import PROFILE_PATH, NOT_PROFILE, Page, clean

LISTING, MENTION = 'listing', 'mention'


def name_pattern(name):
    parts = [re.escape(part) for part in re.findall(r'\w+', name)]
    return re.compile(r'(?<!\w)' + r'\W{0,3}'.join(parts) + r'(?!\w)', re.I) if parts else None


def confirm_presence(url, name, site=''):
    """Return the page's kind and proof, or None when the page does not name the business."""
    pattern = name_pattern(name)
    try:
        page = Page(*fetch_listing(url))
    except RequestException:
        return None
    if site and domain(page.url) == site:
        return None
    link = next((target for target, _ in page.links() if site and domain(target) == site), '')
    match = pattern and pattern.search(page.text)
    if not match and not link:
        return None
    # A profile page is about the business: its title names it, on a site that lists businesses.
    titled = bool(pattern and pattern.search(page.headings))
    profile = titled and not page.article and (
        bool(PROFILE_PATH.search(page.path) and not NOT_PROFILE.search(page.path)) or bool(DIRECTORY_HEADING.search(f'{page.identity} {page.description}'))
        or bool({'localbusiness', 'organization'} & page.types and DIRECTORY_HEADING.search(page.text[:3000])))
    proof = clean(page.text[max(0, match.start() - 60):match.end() + 90], 200) if match else f'Links to {link}'
    return {'url': page.url, 'site': domain(page.url), 'kind': LISTING if profile else MENTION, 'title': page.title or page.h1,
            'link': link, 'evidence': proof}

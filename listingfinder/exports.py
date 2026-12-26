"""Build Excel and CSV research reports."""
import csv
import io
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from listingfinder.engine import (CATS, FREE_ONLY, FREE_UPGRADES, LIVE, PREVIOUS, PRICE_INVITATION, PRICE_MEMBERSHIP, PRICE_PAID)
from listingfinder.upgrade import quality

FREE = (FREE_ONLY, FREE_UPGRADES)
PAID = (PRICE_PAID, PRICE_MEMBERSHIP, PRICE_INVITATION)
COLUMNS = (
    ('Directory name', 'Directory name', 28), ('Website', 'Homepage', 34), ('Submission URL', 'Submission URL', 46), ('Category', 'Directory type', 22),
    ('Submission type', 'Submission Type', 18), ('Locations', 'Locations served', 26), ('Industry', 'Category', 16), ('Industry fit', 'Industry fit', 30), ('Pricing', 'Pricing status', 14),
    ('Listing cost', 'Listing cost', 12), ('Currency', 'Currency', 10), ('Billing', 'Billing', 12), ('Free listing limits', 'Free limits', 30),
    ('Quality Score', 'Quality Score', 12), ('Confidence', 'Confidence', 12), ('Recommendation', 'Recommendation', 22),
    ('Why', 'Recommendation reason', 40), ('Verification', 'Verification', 20), ('Last verified', 'Checked on', 14), ('Submission route', 'Submission route', 26),
    ('Requirements', 'Requirements', 34), ('Instructions', 'Instructions', 34), ('Website link supported', 'Website link supported', 16),
    ('Contact', 'Contact', 26), ('Registration URL', 'Registration URL', 34), ('Pricing URL', 'Pricing URL', 34), ('Example listing', 'Example listing', 40),
    ('Evidence', 'Evidence', 60), ('Evidence URL', 'Evidence URL', 40), ('Pricing evidence', 'Pricing evidence', 40), ('Pricing checked', 'Pricing checked on', 14),
    ('DA', 'DA', 8), ('PA', 'PA', 8), ('Spam Score (%)', 'Spam score', 12), ('SEO metric source', 'Metric provider', 20), ('SEO metric date', 'Metric date', 14),
    ('SEO metric URL', 'PA URL', 34), ('Competitors listed', 'Competitor presence', 26), ('Your listing', 'Client listing status', 24), ('Missing information', 'Missing information', 30),
    ('Found through', 'Discovery query', 40), ('Notes', 'Note', 30))
REVIEW_COLUMNS = (
    ('Website', 'Website', 28), ('Page to review', 'Submission URL', 46), ('Status', 'Verification', 30), ('Reason', 'Reason', 60), ('Pricing', 'Pricing status', 14),
    ('Location', 'Search region', 24), ('Evidence URL', 'Evidence URL', 46), ('Found through', 'Discovery query', 40), ('Notes', 'Note', 30))
COMPETITOR_COLUMNS = (
    ('Directory name', 'Directory name', 28), ('Competitor', 'Competitor', 24), ('Competitor listing URL', 'Competitor listing URL', 46), ('Your listing', 'Client listing status', 28),
    ('Industry fit', 'Industry fit', 30), ('Location fit', 'Match reason', 34), ('Submission URL', 'Submission URL', 46), ('Pricing', 'Pricing status', 14), ('Listing cost', 'Listing cost', 12),
    ('Quality Score', 'Quality Score', 12), ('Status', 'Verification', 24))
MENTION_COLUMNS = (('Competitor', 'Competitor', 24), ('Page', 'Page URL', 50), ('Website', 'Website', 26), ('Type', 'Type', 18), ('Links to competitor', 'Links to competitor', 16),
                   ('Page title', 'Page title', 40), ('Evidence', 'Evidence', 60))
QUERY_COLUMNS = (('Search', 'query', 60), ('Strategy', 'family', 18), ('Location', 'region', 24), ('Requests', 'requests', 10), ('Results', 'results', 10), ('New websites', 'new', 13),
                 ('Duplicates', 'duplicates', 12), ('Live verified', 'verified', 13), ('Needs review', 'review', 13), ('Rejected', 'rejected', 10))
VIEWS = {'live': 'Live Verified Listings', 'verified': 'Verified and Previously Verified', 'free': 'Free Listings', 'paid': 'Paid Listings', 'industry': 'Industry-Specific Listings',
         'previous': 'Previously Verified Listings', 'seo': 'SEO-Qualified Listings', 'awaiting': 'Listings Awaiting SEO Metrics', 'competitor': 'Competitor Opportunities',
         'review': 'Needs Manual Review', 'rejected': 'Rejected Candidates', 'selected': 'Selected Listings'}


def is_live(row):
    return row.get('Verification') == LIVE


def select(view, research):
    """Return the rows for one view. SEO scores only affect the two SEO views."""
    rows = research['rows']
    live = [row for row in rows if is_live(row)]
    if view == 'competitor':
        return competitor_rows(research)
    return {
        'live': live, 'verified': [*live, *(row for row in rows if row.get('Verification') == PREVIOUS)],
        'free': [row for row in live if row.get('Pricing status') in FREE], 'paid': [row for row in live if row.get('Pricing status') in PAID],
        'industry': [row for row in live if (row.get('Industry fit') or '').startswith(('Specialises', 'Covers'))
                     or (row.get('Industry fit') or '').startswith('Mentions') and row.get('Category') in CATS and row.get('Directory type') == 'Industry directory'],
        'previous': [row for row in rows if row.get('Verification') == PREVIOUS],
        'seo': [row for row in live if quality(row) in ('Preferred', 'Acceptable', 'Trust review')],
        'awaiting': [row for row in live if quality(row) == 'Missing scores'],
        'review': research['pending_rows'], 'rejected': research['rejected_rows'], 'selected': [*rows, *research['pending_rows']]}[view]


def competitor_rows(research):
    known = {row['Website']: row for row in (*research['rows'], *research['pending_rows'])}
    found = []
    for site, names in research.get('presence', {}).items():
        base = known.get(site, {'Website': site, 'Directory name': site, 'Verification': 'Not checked for submissions'})
        for name, url in names.items():
            found.append(dict(base, Competitor=name, **{'Competitor listing URL': url, 'Directory name': base.get('Directory name') or site}))
    return sorted(found, key=lambda row: -(row.get('Quality Score') or 0))


def value_of(row, key):
    value = row.get(key)
    if isinstance(value, (list, tuple)):
        value = ' · '.join(map(str, value))
    if value is None or isinstance(value, dict):
        return ''
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub('', value)[:32000]
    return value


def safe_csv(value):
    """Stop a spreadsheet from running publisher text as a formula."""
    return "'" + value if isinstance(value, str) and re.match(r'\s*[=+\-@\t\r|%]', value) else value


def columns_for(view):
    return REVIEW_COLUMNS if view in ('review', 'rejected') else COMPETITOR_COLUMNS if view == 'competitor' else COLUMNS


def csv_file(view, rows):
    out = io.StringIO(newline='')
    writer = csv.writer(out)
    columns = columns_for(view)
    writer.writerow([title for title, _, _ in columns])
    for row in rows:
        writer.writerow([safe_csv(value_of(row, key)) for _, key, _ in columns])
    return io.BytesIO(('\ufeff' + out.getvalue()).encode('utf-8'))


def add_sheet(book, title, columns, rows, empty='No rows in this section.'):
    sheet = book.create_sheet(title[:31])
    sheet.append([name for name, _, _ in columns])
    for number, row in enumerate(rows, 2):
        for position, (_, key, _) in enumerate(columns, 1):
            cell = sheet.cell(number, position)
            value = value_of(row, key)
            cell.value = value if value != '' else None
            if isinstance(value, str) and value:
                # Text from websites is always text, never a formula.
                cell.data_type = 's'
                cell.quotePrefix = value[0] in '=+-@'
                if re.match(r'https?://[^\s]+$', value) and len(value) <= 2000:
                    cell.hyperlink = value
                    cell.font = Font(color='1F5FBF', underline='single')
            cell.alignment = Alignment(vertical='top', wrap_text=isinstance(value, str) and len(value) > 30)
    if not rows:
        sheet.cell(2, 1, empty)
    style(sheet, [width for _, _, width in columns])
    return sheet


def style(sheet, widths):
    for cell in sheet[1]:
        cell.fill, cell.font = PatternFill('solid', fgColor='17263E'), Font(color='FFFFFF', bold=True)
        cell.alignment = Alignment(vertical='center', wrap_text=True)
    sheet.freeze_panes = 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def pairs_sheet(book, title, pairs):
    return add_sheet(book, title, (('Item', 'item', 44), ('Value', 'value', 90)), [{'item': item, 'value': value} for item, value in pairs])


def finish(book):
    out = io.BytesIO()
    book.save(out)
    out.seek(0)
    return out


def view_file(view, rows):
    book = Workbook()
    book.remove(book.active)
    add_sheet(book, VIEWS[view], columns_for(view), rows)
    return finish(book)


def complete_report(research):
    book = Workbook()
    book.remove(book.active)
    statistics, brief = research['statistics'], research['brief']
    metrics = sum(row.get('DA') is not None for row in research['rows'])
    listed = lambda name: ', '.join(brief.get(name) or []) or 'Not given'
    add_sheet(book, 'All Listings', COLUMNS, research['rows'], 'No listings were found in this research.')
    pairs_sheet(book, 'Research Summary', [
        ('Report date', datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%Y-%m-%d %H:%M IST')),
        ('Result', research['message']), ('Website', research.get('site') or 'Not given'), ('Business name', brief.get('business_name') or 'Not given'),
        ('Research category', research['research_category']), ('Submission type', brief['submission_type']), ('Industries', listed('industries')),
        ('Sub-industry', brief.get('sub_industry') or 'Not given'), ('Products and services', listed('products')), ('Keywords', listed('keywords')),
        ('Locations', listed('regions')), ('Competitors', ', '.join(item['name'] or item['domain'] for item in brief.get('competitors', [])) or 'Not given'),
        ('Pricing preference', brief['pricing'].capitalize()), ('Target', research['target']), ('Live-verified listings', statistics['Live verified']),
        ('Free or freemium', len(select('free', research))), ('Paid or membership', len(select('paid', research))),
        ('Price not published', sum(is_live(row) and row.get('Pricing status') not in (*FREE, *PAID) for row in research['rows'])),
        ('Listings with SEO metrics', metrics), ('Research time (seconds)', statistics['Research time (seconds)']),
        ('Search requests used', statistics['Search requests']), ('Estimated search cost (US$)', statistics['Estimated search cost (US$)']),
        ('About the Quality Score', 'ListingFinder calculates it from its own evidence. It is not DA, PA or Spam Score.'),
        ('About SEO metrics', 'DA, PA and Spam Score appear only when Moz or an imported file supplied them. Blank means unavailable.'),
        ('About live verified', "The publisher's own page was read during this research and showed a submission route.")])
    for view in ('live', 'free', 'paid', 'industry', 'previous', 'seo', 'awaiting', 'competitor', 'review', 'rejected'):
        add_sheet(book, VIEWS[view], columns_for(view), select(view, research))
    sheet = pairs_sheet(book, 'Research Statistics', statistics.items())
    start = sheet.max_row + 2
    for offset, row in enumerate([{key: title for title, key, _ in QUERY_COLUMNS}, *research['queries']]):
        for position, (_, key, _) in enumerate(QUERY_COLUMNS, 1):
            cell = sheet.cell(start + offset, position, value_of(row, key))
            if isinstance(cell.value, str):
                cell.data_type = 's'
            if not offset:
                cell.font = Font(bold=True)
    if research.get('mentions'):
        add_sheet(book, 'Competitor Mentions', MENTION_COLUMNS, research['mentions'])
    return finish(book)

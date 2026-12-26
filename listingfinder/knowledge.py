"""Remember every directory a search has verified, so later searches can start from them and check them again."""
import json
from datetime import date

from listingfinder import storage
from listingfinder.brief import GENERAL
from listingfinder.engine import (ACCESS_BLOCKED, ELIGIBLE, GLOBAL_SUBMISSION_TYPES, LIVE, country_of)

LIMIT = 400


def remember(rows, kind, checks):
    """Save live results, and the outcome of each check for directories already known."""
    today = date.today().isoformat()
    with storage.connect() as db:
        for row in rows:
            site = row['Website']
            saved = {key: value for key, value in row.items() if key not in (
                'downloaded', 'listing_key', 'Discovery query', 'Competitor presence', 'Competitor listing URL', 'Client listing status')}
            earlier = db.execute('SELECT record FROM directories WHERE domain=? AND kind=?', (site, kind)).fetchone()
            if earlier:
                before = json.loads(earlier[0])
                saved['Locations served'] = list(dict.fromkeys([*row['Locations served'], *before.get('Locations served', [])]))[:40]
                saved['Industries seen'] = list(dict.fromkeys([row['Category'], *before.get('Industries seen', [])]))
            else:
                saved['Industries seen'] = [row['Category']]
            db.execute('''INSERT INTO directories VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (domain, kind) DO UPDATE SET
                record=excluded.record, status=excluded.status, quality=excluded.quality, checked=excluded.checked''',
                       (site, kind, json.dumps(saved, ensure_ascii=False), LIVE, row.get('Quality Score') or 0, today, today))
            if query := row.get('Discovery query'):
                db.execute('INSERT INTO directory_queries VALUES (?, ?, ?) ON CONFLICT (domain, kind, query) DO NOTHING', (site, kind, query))
        for site, status, reason in checks:
            if status != LIVE and db.execute('SELECT 1 FROM directories WHERE domain=? AND kind=?', (site, kind)).fetchone():
                # Keep the last good record. Only its current status changes.
                db.execute('UPDATE directories SET status=? WHERE domain=? AND kind=?', (status, site, kind))
            elif status != LIVE:
                continue
            db.execute('INSERT INTO directory_checks VALUES (?, ?, ?, ?, ?)', (site, kind, today, status, reason))


def relevant(brief, excluded):
    """Known directories that may suit this brief. Each one is checked again before it counts."""
    with storage.connect() as db:
        saved = db.execute('SELECT domain, record, checked, status FROM directories WHERE kind=? ORDER BY quality DESC',
                           (brief.submission_type,)).fetchall()
    found = []
    countries = {country_of(region) for region in brief.regions}
    for site, record, checked, status in saved:
        if site in excluded or status not in (LIVE, ELIGIBLE, ACCESS_BLOCKED):
            continue
        row = json.loads(record)
        served = row.get('Locations served') or []
        reached = {country_of(region) for region in served}
        if brief.submission_type not in GLOBAL_SUBMISSION_TYPES and 'Global' not in reached and not countries & reached:
            continue
        # A record limited to one trade is only worth a new check for that trade.
        limited = (row.get('Industry fit') or '').startswith('Specialises')
        if limited and not set(row.get('Industries seen', ())) & (set(brief.industries) - {GENERAL}):
            continue
        region = next((region for region in brief.regions if region in served), brief.regions[0])
        found.append({'url': row['Submission URL'], 'region': region, 'row': row, 'checked': checked})
        if len(found) >= LIMIT:
            break
    return found


def summary():
    with storage.connect() as db:
        total = db.execute('SELECT COUNT(*) FROM directories').fetchone()[0]
        checks = db.execute('SELECT COUNT(*) FROM directory_checks').fetchone()[0]
    return {'directories': total, 'checks': checks}

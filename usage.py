"""Count search requests, so budgets hold across threads, runs and restarts."""
from datetime import datetime, timedelta, timezone
from threading import Lock

import storage
from settings import monthly_requests, price_per_request

_lock = Lock()
_month = {}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _total(provider):
    key = (str(storage.DATABASE), now()[:7], provider)
    if key not in _month:
        with storage.connect() as db:
            row = db.execute('SELECT requests FROM api_usage WHERE month=? AND provider=?', key[1:]).fetchone()
        _month[key] = row[0] if row else 0
    return key


def reserve(provider):
    """Take one request from the monthly allowance, or return False when none is left."""
    with _lock:
        key = _total(provider)
        if _month[key] >= monthly_requests():
            return False
        _month[key] += 1
        with storage.connect() as db:
            db.execute('''INSERT INTO api_usage VALUES (?, ?, 1, 0, '') ON CONFLICT (month, provider)
                DO UPDATE SET requests=api_usage.requests+1''', key[1:])
        return True


def finish(provider, status, billed):
    with _lock, storage.connect() as db:
        if billed:
            db.execute('UPDATE api_usage SET billed=billed+1, last_success=? WHERE month=? AND provider=?',
                       (now(), now()[:7], provider))
        else:
            db.execute('DELETE FROM api_errors WHERE at < ?', ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),))
            db.execute('INSERT INTO api_errors VALUES (?, ?, ?)', (now(), provider, status))


def summary(provider):
    month = now()[:7]
    with storage.connect() as db:
        rows = db.execute('SELECT month, requests, billed, last_success FROM api_usage WHERE provider=?', (provider,)).fetchall()
        errors = db.execute('SELECT at, status FROM api_errors WHERE provider=? ORDER BY at DESC LIMIT 5', (provider,)).fetchall()
    current = next((row for row in rows if row[0] == month), (month, 0, 0, ''))
    return {'month': month, 'month_requests': current[1], 'month_billed': current[2],
            'month_cost': round(current[2] * price_per_request(), 4), 'month_limit': monthly_requests(),
            'total_requests': sum(row[1] for row in rows), 'total_billed': sum(row[2] for row in rows),
            'total_cost': round(sum(row[2] for row in rows) * price_per_request(), 4),
            'last_success': max((row[3] for row in rows), default=''),
            'errors': [{'at': at, 'status': status} for at, status in errors]}

"""Count search requests, so budgets hold across threads, runs and restarts."""
from datetime import datetime, timedelta, timezone
from threading import Lock

from listingfinder import storage
from listingfinder.settings import SERPER, monthly_requests, price_per_request, serper_credits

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


def _spent(provider):
    """Credits billed so far, for a provider whose credits do not renew each month."""
    key = (str(storage.DATABASE), 'all', provider)
    if key not in _month:
        with storage.connect() as db:
            row = db.execute('SELECT SUM(billed) FROM api_usage WHERE provider=?', (provider,)).fetchone()
        _month[key] = row[0] or 0
    return key


def reserve(provider, credits=1):
    """Take one request from the allowance, or return False when it is used up."""
    with _lock:
        key = _total(provider)
        if provider == SERPER:
            spent = _spent(provider)
            waiting = (spent[0], 'open', provider)
            if _month[spent] + _month.get(waiting, 0) + credits > serper_credits():
                return False
            _month[waiting] = _month.get(waiting, 0) + credits
        elif _month[key] >= monthly_requests():
            return False
        _month[key] += 1
        with storage.connect() as db:
            db.execute('''INSERT INTO api_usage VALUES (?, ?, 1, 0, '') ON CONFLICT (month, provider)
                DO UPDATE SET requests=api_usage.requests+1''', key[1:])
        return True


def finish(provider, status, billed, credits=1):
    """Record what a request really cost. A failed request gives its reserved credits back."""
    with _lock, storage.connect() as db:
        if provider == SERPER:
            spent = _spent(provider)
            waiting = (spent[0], 'open', provider)
            _month[waiting] = max(0, _month.get(waiting, 0) - credits)
            _month[spent] += billed
        if billed:
            db.execute('UPDATE api_usage SET billed=billed+?, last_success=? WHERE month=? AND provider=?',
                       (billed, now(), now()[:7], provider))
        if status not in ('ok', 'empty'):
            db.execute('DELETE FROM api_errors WHERE at < ?', ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),))
            db.execute('INSERT INTO api_errors VALUES (?, ?, ?)', (now(), provider, status))


def summary(provider):
    month, price = now()[:7], price_per_request(provider)
    with storage.connect() as db:
        rows = db.execute('SELECT month, requests, billed, last_success FROM api_usage WHERE provider=?', (provider,)).fetchall()
        errors = db.execute('SELECT at, status FROM api_errors WHERE provider=? ORDER BY at DESC LIMIT 5', (provider,)).fetchall()
    current = next((row for row in rows if row[0] == month), (month, 0, 0, ''))
    billed = sum(row[2] for row in rows)
    limit, used = (serper_credits(), billed) if provider == SERPER else (monthly_requests(), current[1])
    return {'month': month, 'month_requests': current[1], 'month_billed': current[2], 'month_cost': round(current[2] * price, 4),
            'renews': provider != SERPER, 'limit': limit, 'used': used, 'left': max(0, limit - used),
            'total_requests': sum(row[1] for row in rows), 'total_billed': billed, 'total_cost': round(billed * price, 4),
            'last_success': max((row[3] for row in rows), default=''),
            'errors': [{'at': at, 'status': status} for at, status in errors]}

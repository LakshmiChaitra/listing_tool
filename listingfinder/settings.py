"""Server-side settings and research budgets. Values come from the environment, or a local .env file that Git ignores."""
import os
from dataclasses import asdict, dataclass

from listingfinder.paths import ROOT

ENV_FILE = ROOT / '.env'
KEYS = ('LISTINGFINDER_SERPER_API_KEY', 'LISTINGFINDER_SERPER_CREDITS', 'LISTINGFINDER_SERPER_PRICE_PER_1000', 'LISTINGFINDER_SERPER_RESULTS',
        'LISTINGFINDER_SERPER_CACHE_HOURS', 'LISTINGFINDER_SERPER_REQUESTS_PER_SECOND', 'LISTINGFINDER_BRAVE_API_KEY', 'LISTINGFINDER_BRAVE_PRICE_PER_1000', 'LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND',
        'LISTINGFINDER_MONTHLY_REQUESTS', 'LISTINGFINDER_PUBLIC_RUN_REQUESTS',
        'LISTINGFINDER_OPENAI_API_KEY', 'LISTINGFINDER_OPENAI_MODEL',
        'LISTINGFINDER_SEARCH_BUDGET', 'LISTINGFINDER_PAGE_BUDGET', 'LISTINGFINDER_MAX_SECONDS',
        'LISTINGFINDER_SATURATION_SEARCHES', 'LISTINGFINDER_REQUIRE_USER_KEY')


@dataclass(frozen=True)
class Limits:
    """The most one research job may use. A job stops earlier when it reaches its target."""
    target: int
    requests: int
    pages: int
    seconds: int
    depth: int = 2
    workers: int = 14
    cost: float = 0.0  # US dollars, 0 for no separate limit

    def as_dict(self):
        return asdict(self)


MODES = {
    'quick': Limits(25, 30, 300, 300, 1),
    'deep': Limits(50, 100, 900, 900, 2),
    'advanced': Limits(100, 200, 1800, 1500, 2),
    'exhaustive': Limits(200, 400, 3600, 2700, 3),
}
CUSTOM_RANGES = {'target': (1, 500), 'requests': (1, 1000), 'pages': (10, 6000), 'seconds': (30, 7200),
                 'depth': (0, 3), 'workers': (1, 24)}
LEGACY_TARGETS = {50: 'deep', 100: 'advanced'}


def load_env_file(path=ENV_FILE):
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        key, separator, value = line.partition('=')
        value = value.strip().strip('"\'')
        if separator and key.strip() in KEYS and value:
            os.environ.setdefault(key.strip(), value)


def positive(name, default, ceiling):
    try:
        value = int(os.getenv(name, ''))
    except ValueError:
        return default
    return min(value, ceiling) if value > 0 else default


def decimal(name, default):
    try:
        value = float(os.getenv(name, ''))
    except ValueError:
        return default
    return value if 0 <= value < 10_000 else default


SERPER, BRAVE = 'Serper Google Search', 'Brave Search API'


def price_per_request(provider=BRAVE):
    """US dollars for one search credit. Serper starts with free credits, so it costs nothing until the owner sets a price.
    Brave listed US$5 per 1,000 requests in December 2026."""
    if provider == SERPER:
        return decimal('LISTINGFINDER_SERPER_PRICE_PER_1000', 0.0) / 1000
    return decimal('LISTINGFINDER_BRAVE_PRICE_PER_1000', 5.0) / 1000


def serper_credits():
    """Credits this app may use in total. The default is the free amount Serper gives a new account once."""
    return positive('LISTINGFINDER_SERPER_CREDITS', 2500, 100_000_000)


def monthly_requests():
    """Brave requests this app may send in one calendar month. The default matches the US$5 monthly credit."""
    return positive('LISTINGFINDER_MONTHLY_REQUESTS', 1000, 1_000_000)


def saturation_searches():
    return positive('LISTINGFINDER_SATURATION_SEARCHES', 16, 200)


def server_caps(limits):
    """Apply the limits the server owner set, which no request may exceed."""
    return Limits(limits.target, min(limits.requests, positive('LISTINGFINDER_SEARCH_BUDGET', limits.requests, 1000)),
                  min(limits.pages, positive('LISTINGFINDER_PAGE_BUDGET', limits.pages, 6000)),
                  min(limits.seconds, positive('LISTINGFINDER_MAX_SECONDS', limits.seconds, 7200)),
                  limits.depth, limits.workers, limits.cost)


def research_limits(mode, custom=None):
    """Turn a research mode, or validated custom values, into limits."""
    if mode in MODES:
        return server_caps(MODES[mode])
    if mode != 'custom':
        raise ValueError('Choose a research mode.')
    if not isinstance(custom, dict):
        raise ValueError('Enter the limits for a custom search.')
    values = MODES['deep'].as_dict()
    for name, (low, high) in CUSTOM_RANGES.items():
        value = custom.get(name, values[name])
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            label = {'requests': 'search requests', 'seconds': 'duration in seconds', 'workers': 'parallel checks',
                     'depth': 'crawl depth', 'target': 'target'}.get(name, name)
            raise ValueError(f'Set {label} between {low} and {high}.')
        values[name] = value
    cost = custom.get('cost', 0)
    if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not 0 <= cost <= 100:
        raise ValueError('Set the maximum cost between 0 and 100 US dollars.')
    values['cost'] = float(cost)
    return server_caps(Limits(**values))

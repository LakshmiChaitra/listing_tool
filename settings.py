"""Server-side settings. Values come from the environment, or a local .env file that Git ignores."""
import os
from pathlib import Path

ENV_FILE = Path(__file__).with_name('.env')
KEYS = ('LISTINGFINDER_BRAVE_API_KEY', 'LISTINGFINDER_OPENAI_API_KEY', 'LISTINGFINDER_OPENAI_MODEL',
        'LISTINGFINDER_SEARCH_BUDGET', 'LISTINGFINDER_PAGE_BUDGET', 'LISTINGFINDER_MAX_SECONDS')
TARGETS = (50, 100)
# Limits for one run: provider calls, publishers checked, seconds.
DEFAULT_LIMITS = {50: (30, 400, 150), 100: (60, 900, 270)}


def load_env_file(path=ENV_FILE):
    if not path.is_file():
        return
    for line in path.read_text(encoding='utf-8').splitlines():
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


def run_limits(target):
    calls, pages, seconds = DEFAULT_LIMITS[target]
    return (positive('LISTINGFINDER_SEARCH_BUDGET', calls, 500),
            positive('LISTINGFINDER_PAGE_BUDGET', pages, 1500),
            positive('LISTINGFINDER_MAX_SECONDS', seconds, 900))

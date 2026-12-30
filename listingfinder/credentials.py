"""The Serper key a visitor sends for one research run. It lives in memory only while that run is active."""
import hashlib
import hmac
import logging
import os
import re
from collections import deque
from dataclasses import dataclass, field
from secrets import token_bytes, token_urlsafe
from threading import Lock
from time import monotonic

log = logging.getLogger('listingfinder.credentials')
KEY_HEADER, TOKEN_HEADER = 'X-Serper-Key', 'X-Run-Token'
PRINTABLE = re.compile(r'[!-~]{10,300}')
LOCAL = ('localhost', '127.0.0.1', '::1')
INSECURE = 'This site could not confirm a secure connection, so your key was not used.'
# A run's `user_keys` flag says that the visitor supplied a search key, never the key itself.
SEARCH = 'search'
# Runs saved while visitors could supply only an OpenAI key. They can be opened and exported, but not continued.
RETIRED = 'openai'


@dataclass(eq=False)
class Credentials:
    """One visitor's key. Pass this object along instead of storing the key anywhere else."""
    serper: str = field(default='', repr=False)

    @property
    def kind(self):
        return SEARCH if self.serper else ''

    def clear(self):
        self.serper = ''


def owner_keys_allowed():
    """False when the owner only lets visitors search with their own keys."""
    return os.getenv('LISTINGFINDER_REQUIRE_USER_KEY', '').strip() != '1'


def carries_keys(request):
    return KEY_HEADER in request.headers or TOKEN_HEADER in request.headers


def secure(request):
    """Whether the visitor reached this hosted site over HTTPS. Render ends TLS at its proxy and reports the scheme."""
    schemes = [value.strip().lower() for line in request.headers.getlist('X-Forwarded-Proto') for value in line.split(',')]
    if schemes:
        # A visitor could add a value of their own, so every one of them has to be https.
        confirmed = all(scheme == 'https' for scheme in schemes)
    else:
        host = request.host.rsplit(':', 1)[0].strip('[]')
        confirmed = request.scheme == 'https' or request.remote_addr in LOCAL and host in LOCAL
    if not confirmed:
        shown = [re.sub(r'[^a-z]', '?', scheme[:8]) for scheme in schemes[:5]]
        log.warning('event=insecure-key-refused forwarded=%s scheme=%s', shown, request.scheme)
    return confirmed


def read_keys(request, hosted):
    """Read and check the visitor's key. Raises ValueError with a message that never repeats it."""
    value = request.headers.get(KEY_HEADER)
    if value is None:
        return Credentials()
    value = value.strip()
    if not PRINTABLE.fullmatch(value):
        raise ValueError('The Serper key is not valid. A key has 10 to 300 letters, digits or symbols, with no spaces.')
    if hosted and not secure(request):
        raise ValueError(INSECURE)
    return Credentials(value)


def new_token():
    """Return a control token for the browser, and the hash the server keeps."""
    token = token_urlsafe(32)
    return token, token_hash(token)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def token_matches(token, expected):
    return bool(token and expected) and hmac.compare_digest(token_hash(token), expected)


class TestLimit:
    """Limit connection tests per key, and for the whole site. Keys are remembered only as expiring keyed hashes."""
    __test__ = False  # Not a pytest class.

    def __init__(self, per_key=5, everyone=30, seconds=60):
        self.per_key, self.everyone, self.seconds = per_key, everyone, seconds
        self.secret, self.recent, self.lock = token_bytes(32), deque(), Lock()

    def allow(self, key):
        name = hmac.digest(self.secret, key.encode(), 'sha256')
        with self.lock:
            now = monotonic()
            while self.recent and now - self.recent[0][0] >= self.seconds:
                self.recent.popleft()
            if len(self.recent) >= self.everyone or sum(item == name for _, item in self.recent) >= self.per_key:
                return False
            self.recent.append((now, name))
            return True

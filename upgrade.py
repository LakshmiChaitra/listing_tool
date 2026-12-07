import re
from urllib.parse import urlsplit

MIN_DA = 30
MIN_PA = 25

FREE_BUSINESS = re.compile(
    r'\b(?:free (?:basic |standard )?business listing|(?:add|list|submit|claim) your business (?:for free|free)|'
    r'business listing (?:is |are )?free|free basic listing)\b', re.I,
)


def metric(value):
    try:
        score = float(str(value).strip().removesuffix('%'))
    except ValueError:
        return None
    return score if 0 <= score <= 100 else None


def trust_review(row):
    note = row.get('Trust review note')
    try:
        link = urlsplit(str(row.get('Trust evidence URL') or ''))
        return bool(isinstance(note, str) and note.strip() and link.scheme in ('http', 'https') and link.hostname)
    except ValueError:
        return False


def quality(row):
    da, pa, spam = (metric(row.get(key)) for key in ('DA', 'PA', 'Spam score'))
    if (da is not None and da < MIN_DA) or (pa is not None and pa < MIN_PA):
        return 'Below minimum'
    if spam is not None and spam > 10:
        return 'Trust review' if trust_review(row) and da is not None and pa is not None else 'Avoid'
    if None in (da, pa, spam):
        return 'Missing scores'
    return 'Preferred' if spam < 5 else 'Acceptable'


def authority_sort_key(row):
    pa, da, spam = (metric(row.get(key)) for key in ('PA', 'DA', 'Spam score'))
    return (quality(row) == 'Trust review',
            -(pa if pa is not None else -1), -(da if da is not None else -1),
            spam if spam is not None else 101)


def classify(row):
    tier = quality(row)
    if tier in ('Below minimum', 'Avoid'):
        return 'Rejected'
    if tier != 'Missing scores' and all(row.get(key) for key in
                                       ('Metric provider', 'Metric date', 'Eligibility confirmed', 'Free confirmed')):
        return 'Verified'
    return 'Pending'

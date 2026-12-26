"""ListingFinder Quality Score: a fixed 0-100 formula built from ListingFinder's own evidence.

It is separate from DA, PA and Spam Score, which come from an SEO provider.
"""
from listingfinder.engine import (ACCESS_BLOCKED, ELIGIBLE, FREE_ONLY, FREE_UPGRADES, GENERAL, IRRELEVANT, LIVE, PREVIOUS, PRICE_UNKNOWN,
                    REJECTED, UNVERIFIED)

WEIGHTS = {'Industry relevance': 30, 'Location relevance': 20, 'Submission process': 20, 'Evidence': 15,
           'Directory activity': 10, 'Pricing clarity': 5}
HIGHLY, RECOMMENDED, REVIEW, LOW, NOT = (
    'Highly recommended', 'Recommended', 'Manual review required', 'Low priority', 'Not recommended')


def industry_points(row, brief):
    fit = row.get('Industry fit') or ''
    if fit.startswith(('Specialises', 'Covers')):
        return 30
    if GENERAL in brief.industries:
        return 26
    if fit.startswith('Mentions'):
        return 24
    return {'Open to all industries': 20, 'Lists businesses across many industries': 18}.get(fit, 12)


def location_points(row):
    reason = (row.get('Match reason') or '').split(' · ')[0]
    if reason.startswith('Worldwide directory that also'):
        return 9
    if 'directory that covers' in reason:
        return 15
    return 20 if reason and reason != 'Reviewed publisher record' else 14


def assess_quality(row, brief):
    """Add the score, its breakdown, a confidence level and a recommendation to a row."""
    status = row.get('Verification')
    strength, signals = row.get('Route strength'), row.get('Directory signals')
    points = {
        'Industry relevance': industry_points(row, brief),
        'Location relevance': location_points(row),
        'Submission process': {3: 20, 2: 15, 1: 8}.get(strength, 10),
        'Evidence': min(15, 3 * (signals or 0) + (3 if row.get('Pricing evidence URL') else 0)) if strength else 8,
        'Directory activity': (5 if row.get('Example listing') else 0) + (5 if status == LIVE else 2),
        'Pricing clarity': 0 if row.get('Pricing status') in (None, '', PRICE_UNKNOWN) else 5,
    }
    if status == PREVIOUS:
        # An older check is weaker evidence than a page read today.
        points['Submission process'] = min(points['Submission process'], 12)
        points['Evidence'] = min(points['Evidence'], 8)
    if status in (ELIGIBLE, ACCESS_BLOCKED, UNVERIFIED, IRRELEVANT, REJECTED):
        row.update({'Quality Score': None, 'Confidence': 'Low', 'Score breakdown': {},
                    'Recommendation': REVIEW if status not in (IRRELEVANT, REJECTED) else NOT,
                    'Recommendation reason': row.get('Reason') or row.get('Status') or ''})
        return row
    total = sum(points.values())
    if status == LIVE:
        confidence = 'High' if strength == 3 and (signals or 0) >= 3 else 'Medium' if (signals or 0) >= 2 or strength == 3 else 'Low'
        advice = HIGHLY if total >= 82 and confidence != 'Low' else RECOMMENDED if total >= 66 else LOW if total >= 48 else NOT
    else:
        confidence, advice = 'Low', REVIEW
    missing = [name for name, absent in (
        ('price', row.get('Pricing status') in (None, '', PRICE_UNKNOWN)), ('example listing', not row.get('Example listing')),
        ('website link support', row.get('Website link supported') != 'Yes'), ('SEO metrics', row.get('DA') is None)) if absent]
    best = sorted(WEIGHTS, key=lambda name: points[name] / WEIGHTS[name], reverse=True)[:2]
    reason = row.get('Status') if status == PREVIOUS else (
        f'Strongest on {best[0].lower()} and {best[1].lower()}.' + (
            ' Free to list.' if row.get('Pricing status') in (FREE_ONLY, FREE_UPGRADES) else ''))
    row.update({'Quality Score': total, 'Score breakdown': points, 'Confidence': confidence, 'Recommendation': advice,
                'Recommendation reason': reason, 'Missing information': ', '.join(missing)})
    return row

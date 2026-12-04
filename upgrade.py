import re
from datetime import date
FREE_BUSINESS=re.compile(r'\b(?:free (?:basic |standard )?business listing|(?:add|list|submit|claim) your business (?:for free|free)|business listing (?:is |are )?free|free basic listing)\b',re.I)
def classify(r):
    try:
        da,pa,spam=[float(r[k]) for k in ('DA','PA','Spam score')]
        if spam>=10:return 'Rejected'
        valid=0<=da<=100 and 0<=pa<=100 and 0<=spam<10
    except (ValueError,TypeError,KeyError):valid=False
    return 'Verified' if valid and r.get('Metric provider') and r.get('Metric date') and r.get('Eligibility confirmed') and r.get('Free confirmed') else 'Pending'

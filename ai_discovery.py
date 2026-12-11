"""Optional LLM web search. Every suggested URL still goes through the usual listing verifier."""
import os
from functools import lru_cache
from time import time
from urllib.parse import urlsplit

import requests

from regional_search import LOCALES


def ai_search_enabled():
    return bool(os.getenv('LISTINGFINDER_OPENAI_API_KEY'))


def ai_listing_urls(regions, industry, submission_type):
    return cached_urls(tuple(regions), industry, submission_type, int(time() // 900))


@lru_cache(maxsize=128)
def cached_urls(regions, industry, submission_type, cache_window):
    key = os.getenv('LISTINGFINDER_OPENAI_API_KEY')
    if not key:
        return ()
    tool = {'type': 'web_search'}
    if len(regions) == 1:
        city, *areas = regions[0].split(', ')
        country = LOCALES.get(areas[-1] if areas else city)
        if country:
            location = {'type': 'approximate', 'country': {'uk': 'GB'}.get(country[:2], country[:2].upper())}
            if len(areas) == 1:
                location['region' if areas[0] == 'USA' else 'city'] = city
            elif len(areas) > 1:
                location.update(city=city, region=areas[0])
            tool['user_location'] = location
    payload = {
        'model': os.getenv('LISTINGFINDER_OPENAI_MODEL', 'gpt-6.2-astra'),
        'tools': [tool],
        'tool_choice': 'required',
        'max_tool_calls': 2,
        'max_output_tokens': 1800,
        'reasoning': {'effort': 'low'},
        'store': False,
        'instructions': (
            'Find public submission pages for off-page SEO research. Search the web in the markets below, '
            'using local names and languages where helpful. Cite only actual publisher pages for adding a business, '
            'creating a profile, or making the specified submission. Look for a free placement. '
            'Exclude search engines, maps, listicles, scraped listings and existing company profile pages. '
            'Cite distinct submission pages and preserve their full URLs.'
        ),
        'input': f"Markets: {', '.join(regions)}\nIndustry: {industry}\nSubmission type: {submission_type}",
    }
    response = requests.post('https://api.openai.com/v1/responses', json=payload,
                             headers={'Authorization': f'Bearer {key}'}, timeout=(5, 25))
    response.raise_for_status()
    urls = {}
    for item in response.json().get('output', []):
        if item.get('type') != 'message':
            continue
        for part in item.get('content', []):
            for annotation in part.get('annotations', []):
                url = annotation.get('url')
                if annotation.get('type') != 'url_citation' or not isinstance(url, str) or len(url) > 2048:
                    continue
                try:
                    parsed = urlsplit(url)
                    if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None:
                        urls.setdefault(url, None)
                except ValueError:
                    continue
    return tuple(urls)[:18]

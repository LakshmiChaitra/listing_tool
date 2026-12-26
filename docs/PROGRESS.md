# ListingFinder development progress

Updated 2026-12-26. Branch `brave-research-engine`, local commits only.

## Done

- Search providers: Serper first, Brave optional, free engines as fallback
- Credit saving: credits read from Serper's replies, a total credit limit, result pages kept 72 hours, related searches and submission links reused, no search while waiting websites should reach the target
- tools/benchmark.py: seven live benchmarks behind a credit limit
- Research engine: exact request and cost limits, query planning, adaptation, saturation, roundup discovery, resumable background jobs
- 14 research categories, 7 statuses, evidence checks, pricing, Quality Score, saved directories, competitor checks
- Research screen: website reading, depths and custom limits, live progress, pause, resume, stop, find more, views, filters, notes, shortlist, hide, exports, Search API page
- 12-sheet Excel report, CSV exports, strict SEO export unchanged
- Start.bat for Windows, README, .env.example, render.yaml
- 226 offline tests

## Live results with the free engines, 2026-12-26

Each run was capped at 4.5 minutes. "After" is the last measured run.

| Search | Before | After | Why it stopped |
|---|---|---|---|
| Global business listings | 13 of 100 | 22 of 100 | time cap |
| India business listings | 40 of 100 | 87 of 100 | time cap |
| Dubai retail | 28 of 50 | 46 of 50 | saturated |
| Marketing guest posting | 3 of 50 | 50 of 50 | target |

Audit: 97 of the 205 matches were sampled and judged from their titles, URLs and recorded evidence. Three were wrong or doubtful: releasewire.com (press releases), seodiscovery.com (an article), comfortskillz.com (weak topic match). Rules for the first two were added after this run, so a rerun would not count them. No website appeared twice in a run.

## Not tested yet

- Serper with a real key. Its endpoint and its reply to an invalid key were confirmed on 2026-12-26; result format, credits per page, place names and any query limits on free accounts were tested with made-up replies only
- Brave with a real key: only mocked responses so far
- Moz with a real token
- The new version on Render, and Start.command on a Mac
- USA manufacturing, Houston suppliers and Hyderabad local benchmarks

## Next

1. Put the Serper key in .env as LISTINGFINDER_SERPER_API_KEY and select Test connection on the Search API page (1 credit).
2. After approval, run `python tools/benchmark.py --spend 1000`. The seven benchmarks use at most 1,000 of the 2,500 free credits.
3. Audit those results and adjust the rules.

## Known limits

- Forms built by JavaScript are not rendered.
- Many publishers refuse automated visits (HTTP 403) and stay in Needs review.
- Some paid directories show Unknown when their wording mixes free and paid terms (listloka.com).
- City directories whose name does not match a known city can still count for a whole country.
- Brave's terms on storing results were not found, so result pages stay in memory for one hour only.

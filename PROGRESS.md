# ListingFinder development progress

Updated 2026-12-26. Branch `brave-research-engine`, local commits only.

## Done

- Research engine: Brave client with free-engine fallback, exact request and cost limits, query planning, adaptation, saturation, roundup discovery, resumable background jobs
- 14 research categories, 7 statuses, evidence checks, pricing, Quality Score, saved directories, competitor checks
- Research screen: website reading, depths and custom limits, live progress, pause, resume, stop, find more, views, filters, notes, shortlist, hide, exports, Search API page
- 12-sheet Excel report, CSV exports, strict SEO export unchanged
- Start.bat for Windows, README, .env.example, render.yaml
- 200 offline tests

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

- Brave with a real key: only mocked responses so far
- Moz with a real token
- The new version on Render, and Start.command on a Mac
- USA manufacturing, Houston suppliers and Hyderabad local benchmarks

## Next

1. Add the Brave key and select Test connection on the Search API page.
2. Run the seven benchmarks after approval: at most 1,000 requests, about US$5 at US$5 per 1,000.
3. Audit those results and adjust the rules.

## Known limits

- Forms built by JavaScript are not rendered.
- Many publishers refuse automated visits (HTTP 403) and stay in Needs review.
- Some paid directories show Unknown when their wording mixes free and paid terms (listloka.com).
- City directories whose name does not match a known city can still count for a whole country.
- Brave's terms on storing results were not found, so result pages stay in memory for one hour only.

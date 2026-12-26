Double-click Start.command on macOS, or run bash Start.command from Terminal. The launcher installs missing Python dependencies and opens the local page when the server is ready. Leave the Terminal window open while using ListingFinder.

Choose a submission category from the tabs beside Find listings and Link checker. Find listings starts with Business Listing. The progress popup reports searches and page checks, then shows the result count. Use Free listings for verified free submission links, Needs review for unclear candidates, or Checked pages for every candidate the search attempted to verify.

Auto detects the industry from the homepage when available. If the homepage is unavailable, choose an industry to narrow the search. The default Grammar Workout domain has saved Education notes. Where available, dated publisher references appear alongside live results. Select Global to include worldwide business directories. PDF and Article Submission also show reviewed worldwide publishing platforms. They remain Pending until independent metrics and confirmation are imported.

DA, PA, and Spam Score are available through CSV import. Use Existing listings to paste sites or upload an Excel (.xlsx), PDF, CSV or TXT list. Excel and PDF imports read website addresses and clickable links, then add their domains to the exclusion list. Scanned PDFs need selectable text or clickable links. Saved domains and their subdomains are skipped in search and Excel. The list is stored in the browser.

Target and results

Choose a target of 50 or 100 listings. 100 runs a deeper search. The target counts unique free listings whose publisher page supports the result. If a search ends early, the line above the results gives the actual count, the reason, and how many candidates need review. Select Stop to end a search and keep what it found. Select Find more to continue the same search without repeating finished work. The server keeps a search for 30 minutes. After that, Find more starts again and rechecks the listings you already have.

The Verification column shows where each result comes from:
- Live check: the publisher's page was read in this search and shows a submission route, a free option, and support for your location and industry.
- Publisher review: a saved review with its date. The submission page was online in this search.
- Found in an earlier search: saved from a previous run and not confirmed again. Left out of the count.
- Needs review: the page is blocked, unreadable, or no longer matches its review. Left out of the count.

Free with optional upgrades means a free listing is published beside paid extras. Free trials and generic free accounts do not count as free listings. Needs review also lists new candidates with a submission page but unclear terms. Checked pages lists every page with its outcome and reason.

ListingFinder follows each publisher's robots.txt when it looks for listings. Publishers that refuse automated visits appear under Needs review so you can open them yourself.

Location-based discovery

ListingFinder builds search terms from the submission type, industry, city, state, country and local language, and asks for further result pages while a query keeps finding new publishers. It also reads directory roundups and checks each publisher they link to. City and state searches include national directories that cover the selected country. A business directory counts once and shows every selected location it serves.

Optional search API

The app works without a key. Free public search engines often return empty pages to automated searches, so results vary between runs. A Brave Search API key gives steadier paging and regional results. Brave listed the Search plan at US$5 per 1,000 requests with US$5 of free credit each month in December 2026. A default search uses at most 30 requests for 50 listings or 60 for 100.

- Local: copy .env.example to .env, set LISTINGFINDER_BRAVE_API_KEY, and restart the app.
- Render: open the service, choose Environment, add LISTINGFINDER_BRAVE_API_KEY, and save to redeploy.

LISTINGFINDER_SEARCH_BUDGET, LISTINGFINDER_PAGE_BUDGET and LISTINGFINDER_MAX_SECONDS set the limits for one search. If the key is rejected, the quota runs out or Brave is unavailable, the search continues with the free engines and says so. Brave receives the search terms, which contain the selected markets, industry and submission type. Your website address is not sent.

AI-assisted discovery is separate and works with or without the Brave key. Set LISTINGFINDER_OPENAI_API_KEY the same way. It adds two OpenAI web-search passes, each counted as one provider call. All cited URLs go through the normal listing checks. API usage is billed to your OpenAI project. Set LISTINGFINDER_OPENAI_MODEL to override the default model.

DA, PA and Spam Score workflow

1. Add your website, choose an industry, and open Locations. India, USA and Global are pinned above the searchable country list. Select the locations you want, then click Find listings. Select USA to choose a state or city, or select UAE to choose a city. Leave the city field at All cities for a wider search.
2. Select a Submission type to target one of the 11 supported methods. Business Listing is the default and finds directories with a company submission route.
3. Open Free listings or Qualified listings to see scores. Hover over a score to see the source, date and PA target. “(home)” means the score applies to the directory's homepage.
4. Qualified listings and Excel exports require DA 20+ and Spam Score of 10% or lower, unless a higher Spam Score has documented trust evidence. PA is optional and remains visible where available. Free listings shows the SEO quality and review status for each result.
5. Review the submission route, the free option and eligibility. Record those checks with Confirm free & eligible. This confirmation is saved in the browser.
6. Open Paid under $5 to see publisher-reviewed paid options below US$5 per charge. Each row shows its billing period and pricing source.
7. Click Export new listings to Excel to download new listings from the current search. Sheet1 and Authority metrics include every new listing, with review status, provider and PA scope available in Authority metrics.

Link type

Free listings shows an observed link type automatically when a published publisher example has been checked recently. The source is labeled Publisher example, and Excel labels sample results separately. Check your own published listing to confirm your specific backlink. Without a verified example or published backlink check, the row shows Unknown. Open Check backlink on the row, enter the published listing URL, and select Check link. The check looks for a direct link to the website you searched for. No Follow includes links marked sponsored or UGC and page-level nofollow directives. Inaccessible pages, missing links and conflicting attributes stay Unknown. The result is saved in this browser and included in Excel.

Link pricing checker

Open Link checker in the main navigation and check the current search results, open a public page with external links, upload an Excel (.xlsx) or PDF file, or paste individual links. Uploaded files can be up to 5 MB and the checker processes up to 600 unique URLs. PDFs need selectable text or clickable links. For a public page it reads linked or plain-text URLs in website tables and checks up to 600 unique links. Enter a table section heading to narrow a long list. It marks each link Free, Paid, Free + paid, or Unknown using public publisher terms and links to any pricing evidence it finds.

Antops free options inside Link checker shows the publisher-verified free routes from the Antops No Follow Profile Listing table, including free plans with optional paid upgrades.

Report history

Free listings shows submission URLs from current results and matches previously found for the same site, industry selection and locations. Rows retained from earlier searches are labeled Previously found. Listings already in a report are labeled Already downloaded. Select New for Excel in the results Show menu to see only the listings eligible for your next report. Searching and previewing leave the download history untouched.

The hosted app records a listing once your browser receives the Excel report. The local app records it when it prepares the report. Future reports skip recorded listing URLs. The app treats common tracking parameters, www, and trailing slashes as variations of the same URL. Distinct submission pages can each appear once. If all listings were exported before, the app shows “No new listings to export.”

Download history is stored locally and persists across searches and restarts.

Hosted setup

Deploy render.yaml from this repository's main branch on Render. The Blueprint uses a public free service in Singapore. Visitors can open the HTTPS URL directly. Public searches show the bundled authority scores where available. The existing-sites uploader reads website addresses from XLSX, PDF, CSV or TXT.

The hosted app keeps its URL when Render sleeps. Allow about a minute for the first request after inactivity. The free deployment stores previous search results, imported scores and Excel download history in this browser. They survive app redeploys and browser restarts. Use the same browser and website URL to retain them. Clearing site data or using another browser starts a new history.

The local launcher keeps using SQLite. Private hosting can use LISTINGFINDER_PASSWORD and an optional DATABASE_URL for shared PostgreSQL history when LISTINGFINDER_PUBLIC is disabled.

Tests

Install pytest and run python -m pytest tests. The tests use an offline fake web and make no network requests. To try the page against the same fake web, run python tests/mock_server.py 8791 mock-data and open http://127.0.0.1:8791/.

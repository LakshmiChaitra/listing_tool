ListingFinder

ListingFinder searches the web for places where a business can list itself, opens each publisher's own pages, and reports the ones that really accept submissions. It finds and checks opportunities. It does not submit anything.

Start on Windows

1. Install Python 3.11 or later from python.org and tick "Add python.exe to PATH".
2. Double-click Start.bat. The first start creates a .venv folder and installs the packages, which takes a few minutes.
3. The page opens at http://127.0.0.1:8765. Keep the window open while you use it.

Start on macOS

Double-click Start.command, or run bash Start.command in Terminal. Keep the Terminal window open.

Add the Serper key

Serper returns Google results and is the only key ListingFinder needs. Its website offers 2,500 free queries to a new account without a credit card.

1. Create an account at https://serper.dev and copy the API key.
2. Local: copy .env.example to .env in this folder and put the key after LISTINGFINDER_SERPER_API_KEY=
   Render: open the service, choose Environment, and add LISTINGFINDER_SERPER_API_KEY.
3. Restart the app, open Search API at the top, and select Test connection. It uses one credit.

One search request returns up to 10 results and normally uses one credit. The app counts credits from Serper's own replies, stops at LISTINGFINDER_SERPER_CREDITS (2,500 by default), and shows what is left. Your Serper dashboard has the exact balance.

To save credits, ListingFinder keeps result pages for 72 hours, so repeating or resuming a search does not pay for them again. It also stops searching once the websites already waiting should reach your target.

The key stays on the server. It is never sent to the browser, written to logs or added to reports. Git ignores .env. Serper receives your search terms: locations, industry, products, keywords and competitor names.

Without a key the app uses free public search engines, which often return nothing or time out. Brave Search is an optional second provider: set LISTINGFINDER_BRAVE_API_KEY and it takes over when Serper is not set or runs out. Brave asks for a payment card.

Moz scores (optional)

DA, PA and Spam Score come from Moz or from a CSV you import. Without them listings are still verified, scored and exported, and the score columns say Unavailable. To connect Moz, set MOZ_API_TOKEN in the same way. MOZ_MONTHLY_ROWS limits how many rows it may use.

Research

1. Enter a website and select Read website for suggested details, or fill in the details yourself. The website is optional. Check the suggestions, because they are inferred from public pages.
2. Choose industries, locations, a research category and a price preference. Business details and competitors make the searches more specific.
3. Choose a depth. The line beside Start research shows the most it can use and cost.

   Quick: 25 listings, 30 searches, 300 websites, 5 minutes
   Deep: 50 listings, 100 searches, 900 websites, 15 minutes
   Advanced: 100 listings, 200 searches, 1,800 websites, 25 minutes
   Exhaustive: 200 listings, 400 searches, 3,600 websites, 45 minutes
   Custom: your own target, limits and cost limit

Research stops at the target, at any limit, when new searches stop finding anything, or when you stop it. The reason is always shown. A target is a goal, not a promise: the count only includes pages that passed the checks.

The work runs on the server, so you can refresh or close the page and return to it. Pause holds it, Stop keeps what was found, and Find more continues without repeating finished work. Earlier research stays available for 30 days in the list above the results.

What the statuses mean

- Live verified: the publisher's own page was read in this research. It shows a way to submit, and it fits the chosen location and industry. Only these count toward the target.
- Previously verified: found in an earlier check and not confirmed today.
- Eligible, submission needs review: a likely directory whose form, location or terms could not be confirmed.
- Access blocked: the publisher refuses automated visits, or its robots.txt asks tools to stay away. Open it yourself.
- Unverified: the website could not be read.
- Irrelevant and Rejected: with the reason.

A Live verified page was checked by rules, not by a person. Open the publisher's page before you submit.

Quality Score

The score runs from 0 to 100: industry relevance 30, location relevance 20, submission process 20, evidence 15, directory activity 10, pricing clarity 5. It does not use DA, PA or Spam Score. Details shows the breakdown, the evidence and what is not known.

Exports

Complete report is an Excel workbook with 12 sheets. Each view can also be exported to Excel or CSV. New SEO-qualified listings only is the strict report: DA 20 or more, Spam Score 10% or less, and no listing that an earlier strict report already included. Notes are included and hidden websites are left out.

Existing listings

Paste websites or upload an Excel, PDF, CSV or TXT file under Existing listings to leave them out of research and reports. Scanned PDFs need selectable text or clickable links.

Limits you can set

Put these in .env, or in Environment on Render.

- LISTINGFINDER_SERPER_CREDITS: the most Serper credits in total, 2,500 by default
- LISTINGFINDER_SERPER_PRICE_PER_1000: a price for cost estimates if you buy credits, 0 by default
- LISTINGFINDER_SERPER_CACHE_HOURS: how long result pages are kept, 72 by default, 0 for off
- LISTINGFINDER_SERPER_RESULTS: results per request, 10 by default. More than 10 is counted as two credits
- LISTINGFINDER_SERPER_REQUESTS_PER_SECOND: the request rate, 5 by default
- LISTINGFINDER_MONTHLY_REQUESTS, LISTINGFINDER_BRAVE_PRICE_PER_1000, LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND: the same limits for Brave
- LISTINGFINDER_PUBLIC_RUN_REQUESTS: the most requests for one search on a public site
- LISTINGFINDER_SEARCH_BUDGET, LISTINGFINDER_PAGE_BUDGET, LISTINGFINDER_MAX_SECONDS: ceilings for every search
- LISTINGFINDER_SATURATION_SEARCHES: unproductive searches before research stops, 16 by default

Usage figures are the app's own count. The provider's dashboard has the exact amount.

AI-assisted discovery is optional and off unless LISTINGFINDER_OPENAI_API_KEY is set. It is billed by OpenAI.

Link type

The Details panel shows an observed link type automatically when a published publisher example has been checked recently. The source is labeled Publisher example, and Excel labels sample results separately. Check your own published listing to confirm your specific backlink. Without a verified example or published backlink check, the row shows Unknown. Open Details on the row and choose Check backlink, enter the published listing URL, and select Check link. The check looks for a direct link to the website you searched for. No Follow includes links marked sponsored or UGC and page-level nofollow directives. Inaccessible pages, missing links and conflicting attributes stay Unknown. The result is saved in this browser and included in Excel.

Link pricing checker

Open Link checker in the main navigation and check the current search results, open a public page with external links, upload an Excel (.xlsx) or PDF file, or paste individual links. Uploaded files can be up to 5 MB and the checker processes up to 600 unique URLs. PDFs need selectable text or clickable links. For a public page it reads linked or plain-text URLs in website tables and checks up to 600 unique links. Enter a table section heading to narrow a long list. It marks each link Free, Paid, Free + paid, or Unknown using public publisher terms and links to any pricing evidence it finds.

Antops free options inside Link checker shows the publisher-verified free routes from the Antops No Follow Profile Listing table, including free plans with optional paid upgrades.

Saved data

Local data is kept in SQLite files in this folder: research.sqlite3 for research, saved directories and usage, and the existing files for scores and report history. Git ignores them. Saved directories are checked again before they appear as Live verified.

Folders

- Start.bat, Start.command, server.py: start the app
- listingfinder: the Python code
- web: the page, its styles and scripts
- data: built-in lists of places, search words and reviewed listings
- tools: benchmark.py runs live benchmarks and spends search credits
- tests: automated tests
- docs: development progress
- reports: benchmark and sample reports, kept out of Git

.env and the .sqlite3 databases stay in the main folder, beside server.py.

Render

Deploy render.yaml from the main branch. The service is public, so visitors use your credits. Keep LISTINGFINDER_PUBLIC_RUN_REQUESTS low. On Render's free plan the disk is cleared when the service restarts, which also resets the app's credit count and saved result pages. If you add Brave, set a spending limit in its dashboard. Use DATABASE_URL with PostgreSQL to keep data. The first request after a quiet period takes about a minute. Private hosting can set LISTINGFINDER_PASSWORD.

Known limits

- Forms that only appear after JavaScript runs are recognised from page titles and links, not by running the page.
- Competitor mentions are pages the search found. They are not a full backlink index.
- A directory for one city can appear in a search for its whole country.

Tests

Install pytest and run python -m pytest tests. The tests use made-up pages and make no network requests. To try the page against the same made-up web, run python tests/mock_server.py 8791 mock-data and open http://127.0.0.1:8791/. Those results are not real listings.

# ListingFinder

**ListingFinder finds websites where a business can list itself, checks each one, and gives you a report you can work from.**

It is built for SEO and off-page link building. You describe a business: its industry, its locations and, if you like, its website and competitors. ListingFinder searches the web, opens each publisher's own pages, and keeps the ones that show a real way to submit. It records the price, the evidence and a quality score for each, then exports everything to Excel or CSV.

It finds and checks opportunities. **It does not submit anything for you.**

## Contents

- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [API keys](#api-keys)
- [Using the tool](#using-the-tool)
- [Understanding the results](#understanding-the-results)
- [Exports](#exports)
- [Link checker](#link-checker)
- [Settings](#settings)
- [Project structure](#project-structure)
- [Data and privacy](#data-and-privacy)
- [Deploying to Render](#deploying-to-render)
- [Tests](#tests)
- [Known limits](#known-limits)

## What it does

| Feature | What you get |
|---|---|
| Listing research | Searches by industry, location, category and price, with live progress, pause, resume, stop and find more |
| Page checks | Reads the publisher's own pages for a submission route, location fit, industry fit and pricing |
| Quality Score | A 0 to 100 score with its breakdown and evidence |
| Website reading | Suggests business details from a website you enter |
| Competitor research | Finds directories that list your competitors, and public pages that mention them |
| Result tools | Views, filters, notes, shortlist, hide and selectable columns |
| Exports | A 13-sheet Excel report, or any single view as Excel or CSV |
| Link checker | Checks whether links you supply are free or paid |
| Backlink check | Shows whether a published listing links to your site, and the link type |
| SEO metrics (optional) | DA, PA and Spam Score from Moz or an imported CSV |
| Existing listings | Leaves out websites where you are already listed |

**Research categories (14):** general business listings, local citations, manufacturing directories, industrial supplier directories, B2B supplier directories, industry-specific directories, guest posting, trade associations, chambers of commerce, business marketplaces, exporter and importer directories, professional directories, competitor listing discovery, and public competitor mentions.

**Submission types (11):** directory, business listing, article, blog, guest posting, social bookmarking, classified, profile creation, PDF, image and wiki.

## How it works

1. **Describe the business.** Enter the details, or let the tool suggest them from a website.
2. **Plan the searches.** It builds varied searches from the industry, locations, products and competitors.
3. **Search the web.** It uses Serper (Google results), Brave Search, or free public engines.
4. **Check the publishers.** It opens each website's own pages, follows robots.txt, and looks for a submission route, location, industry and price.
5. **Adapt.** Searches that find good websites lead to more like them. Research stops at the target, at a limit, or when new searches stop finding anything.
6. **Score and report.** Results are scored and grouped, ready to filter and export.

The checks are fixed rules, not AI. AI-assisted discovery is optional, off by default, and only suggests pages; its suggestions go through the same checks.

## Tech stack

| Layer | Technology | Used for |
|---|---|---|
| Language | Python 3.11 or later | All server code |
| Web framework | Flask | Pages and JSON endpoints |
| Front end | HTML, CSS and plain JavaScript | The interface. No framework and no build step |
| Live progress | Streamed JSON lines (NDJSON) | Updates while research runs |
| Background work | Python threads and thread pools | Parallel searches and page checks |
| HTTP | Requests, and Python's `http.client` | API calls, and fetching pages from public addresses only |
| Page reading | Beautiful Soup | Reading publisher pages |
| Domains | tldextract | Recognising pages from the same website |
| Excel and CSV | openpyxl, pandas and Python's `csv` | Reports and imports |
| PDF | pypdf | Reading links from uploaded PDFs |
| Local database | SQLite | Research, saved directories, usage and report history |
| Hosted database | PostgreSQL through psycopg (optional) | Keeping data on a hosted service |
| Production server | Gunicorn | Running on Render |
| Hosting | Render (`render.yaml`) | Optional public or private deployment |
| Tests | pytest | Offline automated tests |

**Outside services**

| Service | Needed? | Used for |
|---|---|---|
| [Serper](https://serper.dev) | Recommended | Google search results |
| Brave Search API | Optional | Second search provider |
| ddgs | Built in | Free search engines when there is no key |
| Moz API | Optional | DA, PA and Spam Score |
| OpenAI API | Optional | AI-assisted discovery |

## Getting started

### Windows

1. Install Python 3.11 or later from [python.org](https://www.python.org) and tick **Add python.exe to PATH**.
2. Double-click `Start.bat`. The first start creates a `.venv` folder and installs the packages, which takes a few minutes.
3. The page opens at http://127.0.0.1:8765. **Keep the black window open while you use the tool.** Closing it stops ListingFinder.

### macOS

Double-click `Start.command`, or run `bash Start.command` in Terminal. Keep the Terminal window open.

### By hand

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python server.py
```

On macOS or Linux, use `.venv/bin/python` instead. Set `LISTINGFINDER_PORT` to use another port.

## API keys

There are two ways to supply keys. A visitor's own Serper key always replaces the site's keys for that visitor's research.

### Your own Serper key, in the browser

Open **Search API** at the top and use **Your API keys**. Paste a Serper key, select **Save**, then **Test**. A test uses 1 credit.

- The key is forgotten when you close the tab, unless you tick **Remember on this device**. Do not tick it on a shared computer.
- The line beside **Start research** shows whose key will be used and the most credits the run can use. The result shows the credits it used.
- With your own key, research uses Serper and then free search. It never uses any of the site's keys, even when yours is rejected or out of credits.
- **Find more** needs your key again. It also needs the browser that started the research, because that browser holds its control token. Without it you can still view and export the research.
- Research on your own key stops when it stays paused for 5 minutes on a public site, or 30 minutes on a private one.

### The site's keys

Copy `.env.example` to `.env` and fill in what you use. On Render, add the same names under **Environment**. Restart the app after a change. Never put real keys in `.env.example`, because Git tracks that file.

#### Serper (recommended)

Serper returns Google results and is the only key most people need. New accounts get 2,500 free queries without a credit card.

1. Create an account at https://serper.dev and copy the API key.
2. Put it after `LISTINGFINDER_SERPER_API_KEY=` in `.env`.
3. Restart the app, open **Search API** at the top and select **Test connection**. This uses one credit.

One search returns up to 10 results and normally uses one credit. The app counts credits from Serper's replies, stops at `LISTINGFINDER_SERPER_CREDITS`, and shows what is left. Your Serper dashboard has the exact balance.

To save credits, result pages are kept for 72 hours, so repeating or resuming a search does not pay for them again. Searching also stops once the websites waiting to be checked should reach your target.

#### Other keys (all optional)

Brave and OpenAI are server settings only. The page does not show them, and research on a visitor's own key never uses them.

- **Brave Search:** set `LISTINGFINDER_BRAVE_API_KEY`. It takes over when Serper is not set or runs out. Brave asks for a payment card.
- **Moz:** set `MOZ_API_TOKEN` for DA, PA and Spam Score. `MOZ_MONTHLY_ROWS` limits its use. You can import a CSV of scores instead. See [DA, PA and Spam Score](#da-pa-and-spam-score).
- **OpenAI:** set `LISTINGFINDER_OPENAI_API_KEY` for AI-assisted discovery. OpenAI bills you for it.

Without any search key the app uses free public search engines, which often return nothing or time out.

## Using the tool

1. Enter a website and select **Read website** for suggested details, or fill them in yourself. Check the suggestions, because they are inferred from public pages.
2. Choose industries, locations, a research category and a price preference. Business details and competitors make searches more specific.
3. Choose a depth. The line beside **Start research** shows the most it can use and cost.

| Depth | Target listings | Searches | Websites | Time limit |
|---|---|---|---|---|
| Quick | 25 | 30 | 300 | 5 minutes |
| Deep | 50 | 100 | 900 | 15 minutes |
| Advanced | 100 | 200 | 1,800 | 25 minutes |
| Exhaustive | 200 | 400 | 3,600 | 45 minutes |
| Custom | Your choice | Your choice | Your choice | Your choice, with an optional cost limit |

A target is a goal, not a promise. Research can stop earlier, and the reason is always shown.

The work runs on the server, so you can refresh or close the page and come back. **Pause** holds it, **Stop** keeps what was found, and **Find more** continues without repeating finished work. Earlier research stays in the list above the results for 30 days.

**Existing listings:** paste websites or upload an Excel, PDF, CSV or TXT file to leave them out of research and reports. Scanned PDFs need selectable text or clickable links.

## Understanding the results

### Statuses

| Status | Meaning |
|---|---|
| Live verified | The publisher's own page was read in this research, shows a way to submit, and fits the location and industry. Only these count toward the target |
| Previously verified | Found in an earlier check and not confirmed today |
| Eligible, submission needs review | A likely directory whose form, location or terms could not be confirmed |
| Access blocked | The publisher refuses automated visits, or its robots.txt asks tools to stay away. Open it yourself |
| Unverified | The website could not be read |
| Irrelevant, Rejected | Not suitable, with the reason |

Live verified means checked by rules, not by a person. Open the publisher's page before you submit.

### Quality Score

| Part | Points |
|---|---|
| Industry relevance | 30 |
| Location relevance | 20 |
| Submission process | 20 |
| Evidence | 15 |
| Directory activity | 10 |
| Pricing clarity | 5 |

This is ListingFinder's own score. It does not use DA, PA or Spam Score. **Details** on a row shows the breakdown, the evidence and what is not known.

### DA, PA and Spam Score

These come from Moz, or from a CSV you import. ListingFinder does not estimate them, so without either the columns say Unavailable. The line below the result tools shows how many listings have scores.

- **Get Moz scores** needs `MOZ_API_TOKEN`. It looks up only listings with no DA or with scores older than 30 days, live-verified ones first. Each website uses one Moz row, up to 50 in one lookup. Research on the site's own keys also does one lookup when it finishes.
- **Import scores (CSV)** reads the file any DA/PA checker exports. It needs column names in the first line: a URL or Domain column, and DA, PA or Spam Score. Enter the date the scores were checked. To get the addresses for a checker, use **Copy submission URLs**.
- Exports include the scores you fetched or imported.
- A public site never uses the owner's Moz rows, so it offers only the import. Imported scores are then kept in your browser, not on the server.

### Link type

To check a specific backlink, open **Details** on a row, choose **Check backlink**, enter your published listing URL and select **Check link**. It looks for a direct link to the website you searched for.

- **No Follow** includes links marked sponsored or UGC, and page-level nofollow rules.
- **Publisher example** means the type came from another listing on that website. Yours may differ.
- **Unknown** means there is no verified example, or the page could not be read, had no link, or gave conflicting signals.

Results are saved in your browser and included in the SEO-qualified report.

## Exports

Select **Export** to download **All listings (complete report)**, an Excel workbook with 13 sheets. It opens on **All Listings**, which holds every live and previously verified listing. The summary, free, paid, industry, SEO, competitor, review, rejected and statistics sheets follow.

- **Single views:** choose one in the Export list to download it as Excel or CSV.
- **New SEO-qualified listings only:** a strict report with DA 20 or more, Spam Score 10% or less (or a recorded trust review), and nothing already included in an earlier strict report.
- Your notes are included. Hidden websites and existing listings are left out.

If nothing downloads, check that the ListingFinder window is still open. After an export you can also select **Download the file again** beside the message.

## Link checker

Open **Link checker** in the main navigation to see whether links are Free, Paid, Free + paid or Unknown, with a link to any pricing evidence found. You can check:

- the current search results
- a public page with external links, with an optional section heading to narrow a long list
- an uploaded Excel (`.xlsx`) or PDF file, up to 5 MB
- links you paste

It handles up to 600 unique links at a time. PDFs need selectable text or clickable links. **Antops free options** shows the publisher-verified free routes from the Antops No Follow Profile Listing table.

## Settings

Put these in `.env`, or under Environment on Render.

| Setting | Default | Meaning |
|---|---|---|
| `LISTINGFINDER_SERPER_CREDITS` | 2500 | Most Serper credits to use in total |
| `LISTINGFINDER_SERPER_PRICE_PER_1000` | 0 | Price for cost estimates if you buy credits |
| `LISTINGFINDER_SERPER_CACHE_HOURS` | 72 | Hours to keep result pages. 0 turns this off |
| `LISTINGFINDER_SERPER_RESULTS` | 10 | Results per request. More than 10 counts as two credits |
| `LISTINGFINDER_SERPER_REQUESTS_PER_SECOND` | 5 | Request rate |
| `LISTINGFINDER_MONTHLY_REQUESTS` | 1000 | Most Brave requests in a calendar month |
| `LISTINGFINDER_BRAVE_PRICE_PER_1000` | 5 | Brave price for cost estimates |
| `LISTINGFINDER_BRAVE_REQUESTS_PER_SECOND` | 10 | Brave request rate |
| `LISTINGFINDER_SEARCH_BUDGET` | Set by depth | Most searches in any research |
| `LISTINGFINDER_PAGE_BUDGET` | Set by depth | Most websites in any research |
| `LISTINGFINDER_MAX_SECONDS` | Set by depth | Longest time for any research |
| `LISTINGFINDER_SATURATION_SEARCHES` | 16 | Unproductive searches before research stops |
| `LISTINGFINDER_PUBLIC_RUN_REQUESTS` | 100 (30 in `render.yaml`) | Most requests for one search on a public site. Does not apply to visitors using their own search key |
| `LISTINGFINDER_REQUIRE_USER_KEY` | Off (1 in `render.yaml`) | 1 stops visitors from using the site's keys. Without their own key they get free search only |
| `MOZ_MONTHLY_ROWS` | 50 | Most Moz rows in a calendar month |

These are read from the computer's or host's environment, not from `.env`:

| Setting | Meaning |
|---|---|
| `LISTINGFINDER_PORT` | Local port, 8765 by default |
| `DATABASE_URL` | PostgreSQL address, used instead of SQLite |
| `LISTINGFINDER_HOSTED` | 1 for a hosted service |
| `LISTINGFINDER_PUBLIC` | 1 to let anyone use a hosted service without a password |
| `LISTINGFINDER_PASSWORD` | Required for private hosting. The username is `listingfinder` |

Usage figures are the app's own count. The provider's dashboard has the exact amount.

## Project structure

```
Start.bat, Start.command   Start the app on Windows or macOS
server.py                  Starts the web server
requirements.txt           Python packages
render.yaml                Render deployment
.env.example               Template for keys and settings
listingfinder/             Python code
  server.py                Pages and endpoints
  credentials.py           Visitors' own Serper keys, control tokens and test limits
  jobs.py                  Background research that survives a page refresh
  discovery.py             Runs one research job
  queries.py               Plans the searches
  search_provider.py       Serper, Brave and free search engines
  engine.py, page_facts.py Check publisher pages
  public_web.py            Fetches public pages and follows robots.txt
  pricing.py               Reads publisher pricing
  scoring.py               Quality Score
  authority.py             Moz and imported SEO metrics
  competitors.py           Competitor checks
  exports.py               Excel and CSV reports
  storage.py, database.py  SQLite and PostgreSQL
web/                       The page, its styles and scripts
data/                      Places, search words and reviewed listings
tools/benchmark.py         Live benchmarks. These spend search credits
tests/                     Automated tests
docs/PROGRESS.md           Development progress
reports/                   Benchmark and sample reports, kept out of Git
```

## Data and privacy

- Local data stays in SQLite files in the main folder, beside `server.py`: `research.sqlite3`, `authority.sqlite3` and `report_history.sqlite3`. Git ignores them and `.env`.
- Shortlists, notes, hidden websites and backlink checks are kept in your browser.
- The site's keys stay on the server. They are never sent to the browser, written to logs or added to reports.
- A visitor's own Serper key stays in that visitor's browser. It is sent in a request header only to start research, find more or test the key. The server holds it in memory while the research is active, then clears it. The database only records that the visitor's own key was used, and a hash of the control token.
- Result pages found with a visitor's key are saved like any others, without the key, so another visitor's identical search may reuse them.
- A hosted site refuses a visitor's key unless the connection is confirmed as HTTPS.
- Search providers receive your search terms: locations, industry, products, keywords and competitor names.
- Saved directories are checked again before they appear as Live verified.

## Deploying to Render

Deploy `render.yaml` from the main branch.

- **The service is public by default.** `LISTINGFINDER_REQUIRE_USER_KEY` is 1, so visitors add their own Serper key or get free search only. If you set it to 0, visitors use your credits, so keep `LISTINGFINDER_PUBLIC_RUN_REQUESTS` low. If you add Brave, set a spending limit in its dashboard.
- For private hosting, remove `LISTINGFINDER_PUBLIC` and set `LISTINGFINDER_PASSWORD`.
- Render's free plan clears the disk when the service restarts, which also resets the app's credit count and saved result pages. Set `DATABASE_URL` to a PostgreSQL database to keep data.
- On the free plan, the first request after a quiet period takes about a minute.

After each deployment, check that visitors' keys work:

1. On the live site, open **Search API**, save your own Serper key and select **Test**. It should say Working. If it says the site could not confirm a secure connection, look for `event=insecure-key-refused` in the Render log. It shows the scheme values Render sent.
2. Start a Quick research. The line beside **Start research** should say "Using your Serper key", and the result should show credits used from your account.
3. Check in the Serper dashboard of the site's own key that its credit count did not change. Use a different Serper account for step 1, or the two counts will be the same.

## Tests

```
python -m pip install pytest
python -m pytest tests
```

The tests use made-up pages and make no network requests. To try the page against the same made-up web, run `python tests/mock_server.py 8791 mock-data` and open http://127.0.0.1:8791/. Those results are not real listings.

## Known limits

- Forms that only appear after JavaScript runs are recognised from page titles and links, not by running the page.
- Many publishers refuse automated visits, so some good directories stay in Needs review.
- Competitor mentions are pages the search found. They are not a full backlink index.
- A directory for one city can appear in a search for its whole country.

Double-click Start.command on macOS, or run bash Start.command from Terminal. The launcher installs missing Python dependencies and opens the local page when the server is ready. Leave the Terminal window open while using ListingFinder.

Auto detects the industry from the homepage when available. If the homepage is unavailable, choose an industry to narrow the search. The default Grammar Workout domain has saved Education notes. Where available, dated publisher references appear alongside live results. Reviewed international options are labeled Global, including when a country is selected. They remain Pending until independent metrics and confirmation are imported.

Search automatically scores accessible submission pages. Use Refresh quality scores to retry. No API token is required. Site quality, page readiness, and risk indicators are local heuristics. DA, PA, and Spam Score are available through CSV import. Use Additional exclusions to hide specific domains from a search.

DA, PA and Spam Score workflow

1. Add your website, choose an industry, and open Locations. India, USA and Global are pinned above the searchable country list. Select the locations you want, then click Find listings.
2. Open SEO analysis or All listings to see scores. Saved scores load automatically. Hover over a score to see the source, date and PA target. “(home)” means the score applies to the directory's homepage.
3. Select a Submission type to target one of the 19 supported methods. General discovery focuses on directories and business listings. For automatic scores on new URLs, copy .env.example to .env, enter your Moz API token in .env, and restart ListingFinder. Find listings and Refresh DA, PA and Spam Score both use the official API when configured. Keep your token in the local file.
4. Without a token, click Copy listing URLs, paste them in https://padacheckers.com/, run the check and export CSV. Import that file under DA, PA and Spam Score. Enter the check date shown in the report. The app remembers the scores for future searches. Missing provider values stay blank in Excel and appear as N/A on the site.
5. Review the actual submission route, free option and eligibility. Metrics alone leave a candidate Pending. For independently confirmed listings, the existing CSV format accepts Website (or URL), DA, PA, Spam score, Metric provider, Metric date, Free confirmed, Eligibility confirmed. Use 1 to confirm each check. Listings need DA of at least 20, PA of at least 15 and Spam Score of 10% or lower to appear or export. Preferred listings have DA of at least 30, PA of at least 20 and Spam Score below 5%. For a higher Spam Score, use Trust review note and Trust evidence URL CSV columns to document a manual exception.
6. Click Export new listings to Excel to download new listings from the current search. Sheet1 and Authority metrics include every new listing, with review status, provider and PA scope available in Authority metrics.

Report history

All listings shows current results and matches previously found for the same site, industry selection and locations. Rows retained from earlier searches are labeled Previously found. Listings already in a report are labeled Already downloaded. Use New for Excel to see only the listings eligible for your next report. Searching and previewing leave the download history untouched.

The hosted app records a listing once your browser receives the Excel report. The local app records it when it prepares the report. Future reports skip recorded listing URLs. The app treats common tracking parameters, www, and trailing slashes as variations of the same URL. Distinct submission pages can each appear once. If all listings were exported before, the app shows “No new listings to export.”

Download history is stored locally and persists across searches and restarts.

Hosted setup

Deploy render.yaml from this repository's main branch on Render. The Blueprint uses a public free service in Singapore. Visitors can open the HTTPS URL directly. Public searches show the bundled authority scores where available. Visitors can import new scores from their own CSV.

The hosted app keeps its URL when Render sleeps. Allow about a minute for the first request after inactivity. The free deployment stores previous search results, imported scores and Excel download history in this browser. They survive app redeploys and browser restarts. Use the same browser and website URL to retain them. Clearing site data or using another browser starts a new history.

The local launcher keeps using SQLite. Private hosting can use LISTINGFINDER_PASSWORD and an optional DATABASE_URL for shared PostgreSQL history when LISTINGFINDER_PUBLIC is disabled.

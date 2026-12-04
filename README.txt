Double-click Start.command on macOS, or run bash Start.command from Terminal. The launcher installs missing Python dependencies and opens the local page when the server is ready. Leave the Terminal window open while using ListingFinder.

Auto detects the industry from the homepage when available. If the homepage is unavailable, choose an industry to narrow the search. The default Grammar Workout domain has saved Education notes. With Global selected, some industries also show dated publisher references alongside live results. They remain Pending until independent metrics and confirmation are imported.

Search automatically scores accessible submission pages. Use Refresh quality scores to retry. No API token is required. Site quality, page readiness, and risk indicators are local heuristics. DA, PA, and Spam Score are available through CSV import. Use Additional exclusions to hide specific domains from a search.

DA, PA and Spam Score workflow

1. Add your website, choose an industry, and open Locations. India, USA and Global are pinned above the searchable country list. Select the locations you want, then click Find listings.
2. Open SEO analysis or All listings to see scores. Saved scores load automatically. Hover over a score to see the source, date and PA target. “(home)” means the score applies to the directory's homepage.
3. For automatic scores on new URLs, copy .env.example to .env, enter your Moz API token in .env, and restart ListingFinder. Find listings and Refresh DA, PA and Spam Score both use the official API when configured. Keep your token in the local file.
4. Without a token, click Copy listing URLs, paste them in https://padacheckers.com/, run the check and export CSV. Import that file under DA, PA and Spam Score. Enter the check date shown in the report. The app remembers the scores for future searches. Missing provider values stay blank in Excel and appear as N/A on the site.
5. Review the actual submission route, free option and eligibility. Metrics alone leave a candidate Pending. For independently confirmed listings, the existing CSV format accepts Website (or URL), DA, PA, Spam score, Metric provider, Metric date, Free confirmed, Eligibility confirmed. Use 1 to confirm each check. Existing verification keeps the Spam Score threshold below 10%.
6. Click Export new listings to Excel to download new listings from the current search. Sheet1 and Authority metrics include every new listing, with review status, provider and PA scope available in Authority metrics.

Report history

All listings shows current results and matches previously found for the same site, industry selection and locations. Rows retained from earlier searches are labeled Previously found. Listings already in a report are labeled Already downloaded. Use New for Excel to see only the listings eligible for your next report. Searching and previewing leave the download history untouched.

The app records a listing when it prepares a download. Future reports skip recorded listing URLs. The app treats common tracking parameters, www, and trailing slashes as variations of the same URL. Distinct submission pages can each appear once. If all listings were exported before, the app shows “No new listings to export.”

Download history is stored locally and persists across searches and restarts.

Hosted setup

The Render Blueprint uses the free service plan in Singapore and a separate PostgreSQL database (for example, Neon Free). The application retains its onrender.com URL when the free service sleeps. Allow about a minute for the first request after inactivity. PostgreSQL keeps report history, saved search results and imported metrics across restarts and redeploys.

Create a free PostgreSQL database and copy its TLS connection string. In Render, create a Blueprint from this repository's main branch and enter that connection string in the DATABASE_URL secret field. The Blueprint generates LISTINGFINDER_PASSWORD. The app username is listingfinder. Use the generated password from the Render Environment tab to sign in at the HTTPS app URL. Keep credentials in the hosting dashboard. For live Moz metrics, set MOZ_API_TOKEN there.

The local launcher uses its existing SQLite files when DATABASE_URL is unset. A fresh hosted database starts with an empty report history and the bundled provider observations. The local database files stay on your computer.

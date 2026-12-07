const browserHistory = (() => {
    const downloadsKey = 'listingfinder:downloads:v1';
    const metricsKey = 'listingfinder:metrics:v1';
    const existingSitesKey = 'listingfinder:existing-sites:v1';
    const reviewsKey = 'listingfinder:confirmed:v1';
    const metricFields = ['DA', 'PA', 'Spam score', 'Metric provider', 'Metric date', 'Metric source',
                          'PA scope', 'PA URL', 'Trust review note', 'Trust evidence URL'];

    function read(key, fallback) {
        try {
            return JSON.parse(window.localStorage.getItem(key)) ?? fallback;
        } catch {
            throw new Error('Browser storage is unavailable. Allow site storage to keep your history.');
        }
    }

    function write(key, value) {
        try {
            window.localStorage.setItem(key, JSON.stringify(value));
        } catch {
            throw new Error('Could not save history. Check your browser storage settings and available space.');
        }
    }

    function searchKey({url, industry, regions, exclude, existing_sites, submission_type}) {
        const address = new URL(url.includes('://') ? url : 'https://' + url);
        const type = submission_type || 'Business Listing';
        const version = ['Business Listing', 'Local Citation Submission'].includes(type) ? 'v3' : 'v2';
        return `listingfinder:search:${version}:` + JSON.stringify([
            address.hostname.replace(/^www\./, ''), industry, [...regions].sort(),
            existing_sites?.join('\n') || exclude.trim(), type,
        ]);
    }

    function downloadedKeys() {
        return new Set(read(downloadsKey, []));
    }

    function markStatus(rows) {
        const downloaded = downloadedKeys();
        for (const row of rows) {
            row.downloaded = downloaded.has(row.listing_key);
        }
    }

    function mergeSearch(key, current) {
        const earlier = read(key, []);
        const merged = new Map(current.map(row => [row.listing_key, row]));
        for (const row of earlier) {
            if (!merged.has(row.listing_key)) {
                merged.set(row.listing_key, {...row, previously_found: true});
            }
        }
        const results = [...merged.values()];
        const metrics = read(metricsKey, {});
        for (const row of results) {
            const values = metrics[row.listing_key];
            if (values && (values['Metric date'] ?? '') >= (row['Metric date'] ?? '')) {
                Object.assign(row, values);
            }
        }
        markStatus(results);
        return results;
    }

    function saveSearch(key, rows) {
        write(key, rows);
    }

    function saveMetrics(rows) {
        const values = read(metricsKey, {});
        for (const row of rows) {
            if (row['Metric provider']) {
                values[row.listing_key] = Object.fromEntries(
                    metricFields.map(field => [field, row[field]])
                );
            }
        }
        write(metricsKey, values);
    }

    async function prepareDownload(rows, getFile) {
        const prepare = async () => {
            const downloaded = downloadedKeys();
            const pending = rows.filter(row => !downloaded.has(row.listing_key));
            if (!pending.length) {
                throw new Error('No new listings to export. All current listings were already included in a report.');
            }
            const result = await getFile(pending);
            for (const row of pending) downloaded.add(row.listing_key);
            write(downloadsKey, [...downloaded]);
            return {...result, skipped: result.skipped + rows.length - pending.length};
        };
        return navigator.locks ? navigator.locks.request(downloadsKey, prepare) : prepare();
    }

    function domainInputs(text) {
        const hosts = new Set();
        for (const token of text.split(/[\s,;"'<>()[\]{}]+/u)) {
            if (!token || (token.includes('@') && !token.includes('://'))) continue;
            try {
                const url = new URL(token.includes('://') ? token : 'https://' + token);
                if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password &&
                    url.hostname.includes('.')) {
                    hosts.add(url.hostname.toLowerCase().replace(/\.$/, ''));
                }
            } catch {}
        }
        return [...hosts];
    }

    return {
        downloadsKey, searchKey, mergeSearch, saveSearch, saveMetrics, markStatus, prepareDownload, domainInputs,
        existingSitesKey, existingSites: () => read(existingSitesKey, []),
        saveExistingSites: domains => write(existingSitesKey, domains),
        reviews: () => read(reviewsKey, []), saveReviews: keys => write(reviewsKey, keys),
    };
})();

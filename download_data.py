# =============================================================================
# download_data.py
# =============================================================================
# Downloads raw clinical trial data from all four public registries into the
# raw_data/ folder structure expected by the ingest_*.py modules.
#
# Registries covered:
#   1. WHO ICTRP  — https://trialsearch.who.int
#   2. EUCTR      — https://www.clinicaltrialsregister.eu
#   3. ISRCTN     — https://www.isrctn.com
#   4. EMA        — https://clinicaldata.ema.europa.eu
#
# Usage:
#   cd clinical_pipeline
#   python download_data.py
#
# Notes:
#   - Each registry is polled up to TARGET (3000) records then stops.
#   - A polite sleep (time.sleep) is added between requests to avoid
#     triggering rate limits or being blocked by the registry servers.
#   - HTTP errors are caught per-request; one failure does not abort the run.
#   - Downloaded files are saved to raw_data/<registry>/ as CSV, JSON, or XML
#     depending on what the registry API provides.
# =============================================================================

import requests       # HTTP library for downloading from registry APIs
import os             # For creating directories and path manipulation
import time           # For sleep() between requests (rate limiting)
import json           # For writing ISRCTN and EMA JSON responses to disk
from xml.etree import ElementTree as ET   # For counting EUCTR XML trial elements


# ── Output directories ────────────────────────────────────────────────────────
# Create all four registry subfolders if they don't already exist.
# exist_ok=True means no error is raised if the folder is already there.
os.makedirs('raw_data/who_ictrp', exist_ok=True)
os.makedirs('raw_data/euctr', exist_ok=True)
os.makedirs('raw_data/isrctn', exist_ok=True)
os.makedirs('raw_data/ema', exist_ok=True)

# ── Shared HTTP headers ───────────────────────────────────────────────────────
# Some registry servers block requests with no User-Agent or with a generic
# Python/requests User-Agent. Using a descriptive browser-style User-Agent
# reduces the chance of being blocked.
HDR = {'User-Agent': 'Mozilla/5.0 (clinical-trial-pipeline; academic research)'}

# Target number of records to collect per registry before stopping.
# Adjust this to collect more or fewer records.
TARGET = 3000


# ==============================================================================
# 1. WHO ICTRP
# ==============================================================================
# The WHO ICTRP search API accepts disease condition keywords and a page offset.
# Each page returns up to 100 records as CSV. We iterate across 8 conditions
# until we hit TARGET total rows across all conditions.
# ==============================================================================
print('\n=== WHO ICTRP ===')
who_total = 0   # Running count of records downloaded so far

# Loop over a set of disease keywords — the WHO API requires a condition filter
for condition in ['cancer', 'diabetes', 'hypertension', 'malaria',
                  'tuberculosis', 'asthma', 'stroke', 'alzheimer']:

    # Stop early if we already have enough records across previous conditions
    if who_total >= TARGET:
        break

    # Paginate through results for this condition (page param is a row offset)
    for start in range(1, 500, 100):   # start=1,101,201,301,401
        if who_total >= TARGET:
            break

        # Build the WHO ICTRP search URL with all required parameters.
        # ExportFields=0 requests a CSV export; ResultsCount=100 is the page size.
        url = (
            f'https://trialsearch.who.int/Trial2.aspx?TrialID=&Title=&Conditions={condition}'
            f'&IntType=&Control=&Phase=&Sponsor=&CntryOfRecruitment=&StudyType='
            f'&SrchBy=&DateCreatedFrom=&DateCreatedTo=&RecordStatusID=&ExportFields=0'
            f'&ResultsCount=100&SearchQuery={condition}&page={start}'
        )

        try:
            # Download the CSV page (timeout=60s to handle slow WHO server)
            r = requests.get(url, headers=HDR, timeout=60)

            # Save the raw bytes to a named file.
            # NOTE: Some WHO pages return HTML error pages instead of CSV —
            # inject_missing.py detects and skips these HTML files.
            fname = f'raw_data/who_ictrp/who_{condition}_{start}.csv'
            with open(fname, 'wb') as f:
                f.write(r.content)

            # Count lines as a proxy for record count (header row + data rows)
            lines = len(r.content.decode('utf-8-sig', errors='replace').splitlines())
            who_total += max(0, lines - 1)   # Subtract 1 for the header row
            print(f'  WHO {condition} page {start}: {lines} lines (total ~{who_total})')

            # Polite delay between requests to avoid rate limiting
            time.sleep(1)

        except Exception as e:
            # Log the error and break out of pagination for this condition.
            # The outer loop will move on to the next condition.
            print(f'  WHO error: {e}')
            break

print(f'WHO done: ~{who_total} records')


# ==============================================================================
# 2. EUCTR (EU Clinical Trials Register)
# ==============================================================================
# The EUCTR REST API provides trial data as XML pages.
# We download one page at a time (up to 100 trials per page) until we have
# TARGET records or the API returns an empty/error response.
# ==============================================================================
print('\n=== EUCTR ===')
euctr_total = 0
page = 1

while euctr_total < TARGET:
    # EUCTR REST download endpoint — returns XML with up to 100 full trial records
    url = (
        f'https://www.clinicaltrialsregister.eu/ctr-search/rest/download/full'
        f'?query=&page={page}&pageSize=100'
    )

    try:
        r = requests.get(url, headers=HDR, timeout=60)

        # Stop if the server returns an error or an empty response
        if r.status_code != 200 or len(r.content) < 100:
            print(f'  EUCTR stopped at page {page}: status {r.status_code}')
            break

        # Save the raw XML page to disk
        fname = f'raw_data/euctr/euctr_page_{page}.xml'
        with open(fname, 'wb') as f:
            f.write(r.content)

        # Count the number of trial records in this XML page.
        # Try proper XML parsing first; fall back to counting the tag as a string.
        try:
            root = ET.fromstring(r.content)
            count = len(list(root))   # Number of direct child elements = number of trials
            if count == 0:
                # Some XML schemas nest trials differently — count the tag literally
                count = r.content.count(b'<clinical_trial>')
        except Exception:
            count = r.content.count(b'<clinical_trial>')

        euctr_total += count
        print(f'  EUCTR page {page}: {count} trials (total {euctr_total})')

        # If fewer than 5 records were returned, assume we've reached the last page
        if count < 5:
            break

        page += 1
        time.sleep(2)   # EUCTR asks for polite crawling — 2s delay between pages

    except Exception as e:
        print(f'  EUCTR error: {e}')
        break

print(f'EUCTR done: {euctr_total} records')


# ==============================================================================
# 3. ISRCTN Registry
# ==============================================================================
# The ISRCTN JSON API supports pagination via limit/offset parameters.
# Response structure varies — we try several known key names to find the
# list of records in whatever structure the API returns.
# ==============================================================================
print('\n=== ISRCTN ===')
isrctn_total = 0
offset = 0   # Row offset for pagination (0, 100, 200, ...)

while isrctn_total < TARGET:
    # ISRCTN public search API — returns JSON with up to 100 records per page
    url = f'https://www.isrctn.com/api/query/format/json?q=&limit=100&offset={offset}'

    try:
        r = requests.get(url, headers=HDR, timeout=60)
        data = r.json()

        # The ISRCTN API has changed its response structure over time.
        # Try each known key name in order of preference.
        batch = (
            data.get('content') or      # Common modern structure
            data.get('trials') or       # Older structure
            data.get('results') or      # Alternative key
            data.get('data') or         # Another alternative
            []                          # Default: empty if none of the above match
        )

        if not batch:
            # Log the actual keys returned so we can update this code if needed
            print(f'  ISRCTN no data at offset {offset}, keys: {list(data.keys())}')
            break

        # Save this page's records as a JSON file
        fname = f'raw_data/isrctn/isrctn_{offset}.json'
        with open(fname, 'w', encoding='utf-8') as f:
            json.dump(batch, f)

        isrctn_total += len(batch)
        print(f'  ISRCTN offset {offset}: {len(batch)} records (total {isrctn_total})')

        # Fewer than 100 records = last page (API has no "last page" flag)
        if len(batch) < 100:
            break

        offset += 100
        time.sleep(2)

    except Exception as e:
        print(f'  ISRCTN error: {e}')
        break

print(f'ISRCTN done: {isrctn_total} records')


# ==============================================================================
# 4. EMA (European Medicines Agency)
# ==============================================================================
# The EMA clinical data API provides medicines index data as JSON pages.
# Similar pattern to ISRCTN: paginate until we have TARGET records or the API
# signals the last page.
# ==============================================================================
print('\n=== EMA ===')
ema_total = 0
page = 0   # EMA uses 0-based page numbering

while ema_total < TARGET:
    # EMA clinical data portal API — returns JSON with published documents
    url = (
        f'https://clinicaldata.ema.europa.eu/api/documents'
        f'?status=published&page={page}&size=100'
    )

    try:
        r = requests.get(url, headers=HDR, timeout=60)
        data = r.json()

        # Try multiple possible response keys (EMA API structure varies by version)
        batch = (
            data.get('content') or
            data.get('documents') or
            data.get('results') or
            data.get('data') or
            []
        )

        if not batch:
            print(f'  EMA no data at page {page}, keys: {list(data.keys())}')
            break

        # Save this page to disk
        fname = f'raw_data/ema/ema_page_{page}.json'
        with open(fname, 'w', encoding='utf-8') as f:
            json.dump(batch, f)

        ema_total += len(batch)
        print(f'  EMA page {page}: {len(batch)} records (total {ema_total})')

        # 'last' flag in the response body signals the final page.
        # Fewer than 10 records also suggests the last page.
        if data.get('last', False) or len(batch) < 10:
            break

        page += 1
        time.sleep(2)

    except Exception as e:
        print(f'  EMA error: {e}')
        break

print(f'EMA done: {ema_total} records')


# ==============================================================================
# Summary
# ==============================================================================
print('\n=== SUMMARY ===')
print(f'WHO:    ~{who_total} records -> raw_data/who_ictrp/')
print(f'EUCTR:  {euctr_total} records -> raw_data/euctr/')
print(f'ISRCTN: {isrctn_total} records -> raw_data/isrctn/')
print(f'EMA:    {ema_total} records -> raw_data/ema/')

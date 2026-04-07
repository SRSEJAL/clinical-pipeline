# =============================================================================
# inject_missing.py
# =============================================================================
# One-off backfill script: loads ISRCTN, EMA, and WHO data into fact_trial
# for sources that were missing after the initial pipeline run.
#
# WHY THIS FILE EXISTS:
#   After the first pipeline run, only 68,868 EUCTR rows were in the database.
#   Three sources were missing because:
#
#   1. WHO — the 40 who_*.csv files in raw_data/who_ictrp/ are HTML error pages
#      (the WHO server returned errors during the download, not real data).
#      Only the WHO_ICTRP_IctrpResults.zip contained real records (~10 rows
#      in the sample zip). The full WHO export was never downloaded.
#
#   2. ISRCTN — the pipeline used the wrong filepath (sample.csv, 3 rows)
#      instead of ISRCTN_search_results.csv (27,942 rows). Fixed in ingest_isrctn.py,
#      but rows already skipped need to be backfilled here.
#
#   3. EMA — same issue: pipeline sent a .csv path, bypassing the .xlsx branch.
#      EMA_medicines_index.xlsx (5,000 rows) was never ingested.
#
# HOW TO RUN:
#   cd clinical_pipeline
#   python inject_missing.py
#
# It is safe to re-run: ON CONFLICT DO NOTHING skips existing rows.
# =============================================================================

import os
import sys
import zipfile
import pandas as pd
from pathlib import Path
from sqlalchemy import create_engine, text
from dotenv import load_dotenv


# ── Database connection ────────────────────────────────────────────────────────
# Load DATABASE_URL from .env in the project root.
load_dotenv()
DB_URL = os.getenv('DATABASE_URL')
if not DB_URL:
    # Exit immediately with a clear message rather than a cryptic AttributeError
    sys.exit("ERROR: DATABASE_URL not found in .env file")

engine = create_engine(DB_URL)


# ── Warehouse schema ───────────────────────────────────────────────────────────
# Only these columns exist in fact_trial. Any extra columns in the source
# DataFrames will be dropped before the INSERT.
VALID_COLS = [
    'trial_id', 'source_id', 'sponsor_id', 'title', 'condition',
    'condition_icd10', 'intervention', 'phase', 'recruitment_status',
    'country', 'date_registration', 'date_enrollment', 'date_completed',
    'target_enrollment'
]

BATCH_SIZE = 500   # Rows per INSERT statement (avoids PostgreSQL parameter limit)

# ── Null sentinel strings ──────────────────────────────────────────────────────
# All of these represent "no data" in the source files and will be replaced
# with pandas NA during cleaning.
NULL_VALS = ['', 'n/a', 'N/A', 'unknown', 'Unknown', 'nan', 'None', 'none', '-']

# ── Recruitment status vocabulary map ─────────────────────────────────────────
# Maps lowercase source strings → canonical warehouse vocabulary.
# Extended from clean.py to handle additional variants seen in WHO and ISRCTN.
STATUS_MAP = {
    'ongoing':                'Recruiting',
    'active, not recruiting': 'Active Not Recruiting',
    'no longer recruiting':   'Active Not Recruiting',
    'completed':              'Completed',
    'terminated':             'Terminated',
    'suspended':              'Suspended',
    'recruiting':             'Recruiting',
    'not recruiting':         'Active Not Recruiting',
    'stopped':                'Terminated',
}

# ── Source-to-warehouse column mapping ────────────────────────────────────────
# Maps { warehouse_col: source_col } per registry.
# Extends the mapping in clean.py with additional fields available for
# WHO and ISRCTN in the full datasets.
SOURCE_FIELD_MAP = {
    'WHO_ICTRP': {
        'trial_id':          'trialid',
        'title':             'public_title',
        'country':           'countries',
        'target_enrollment': 'target_size',
        'date_enrollment':   'date_enrollement',   # WHO source typo
        'date_completed':    'results_date_completed',
        'recruitment_status':'recruitment_status',
        'phase':             'phase',
        'condition':         'condition',
        'intervention':      'intervention',
        'date_registration': 'date_registration',
    },
    'ISRCTN': {
        'trial_id':          'isrctn',
        'title':             'title',
        'country':           'country_of_recruitment',
        'date_enrollment':   'date_of_first_enrolment',
        'date_completed':    'completion_date',
        'target_enrollment': 'target_number_of_participants',
        'recruitment_status':'recruitment_status',
        'phase':             'phase',
        # The ISRCTN column name includes parentheses — must match exactly
        'condition':         'health_condition(s)_or_problem(s)_studied',
    },
    'EMA': {
        'trial_id':     'product_number',
        'title':        'medicine_name',
        'condition':    'therapeutic_area',
        'intervention': 'active_substance',
    },
}


# ==============================================================================
# Helper functions (self-contained copies of clean.py and load_warehouse.py
# logic, slightly extended for this backfill's needs)
# ==============================================================================

def _none_safe(val):
    """
    Convert any pandas null (NA, NaN, NaT) to Python None.
    psycopg2 only understands Python None as SQL NULL — not pandas NA types.
    """
    if val is None:
        return None
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    return val


def clean(df: pd.DataFrame, source: str) -> pd.DataFrame:
    """
    Normalise a raw source DataFrame into the warehouse column schema.

    This mirrors src/clean.py but takes `source` as an explicit argument
    (rather than detecting it from the DataFrame) for clarity in a script
    that processes multiple sources sequentially.

    Parameters
    ----------
    df : pd.DataFrame
        Raw DataFrame with all columns as strings plus a 'source' column.
    source : str
        Registry identifier, e.g. 'WHO_ICTRP', 'ISRCTN', 'EMA'.

    Returns
    -------
    pd.DataFrame
        Cleaned DataFrame ready to upsert, or an empty DataFrame if the
        source has no valid trial_id column.
    """
    df = df.copy()

    # Normalise column names: strip whitespace, lowercase, replace spaces
    df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

    # Replace all null-sentinel strings with pandas NA
    df.replace(NULL_VALS, pd.NA, inplace=True)

    # Look up the column rename map for this source and apply it
    field_map = SOURCE_FIELD_MAP.get(source, {})
    rename = {v: k for k, v in field_map.items() if v in df.columns}
    df = df.rename(columns=rename)

    # Guard: if no trial_id column exists after renaming, skip this source
    if 'trial_id' not in df.columns or df['trial_id'].isna().all():
        print(f"  [WARN] No trial_id found for {source} — skipping")
        return pd.DataFrame()

    # Prefix each ID with the source name for global uniqueness:
    # e.g. "WHO_ICTRP-ACTRN123...", "ISRCTN-ISRCTN10376975", "EMA-EMEA/H/C/000001"
    df['trial_id'] = df['trial_id'].apply(
        lambda x: f"{source}-{x}" if pd.notna(x) else pd.NA
    )

    # Drop rows where trial_id is still null — Supabase enforces NOT NULL on PK
    before = len(df)
    df = df.dropna(subset=['trial_id'])
    dropped = before - len(df)
    if dropped:
        print(f"  [clean] Dropped {dropped} rows with null trial_id")

    # Parse date columns to proper datetime objects
    # errors='coerce': bad dates become NaT instead of raising an exception
    # dayfirst=True: handles European DD/MM/YYYY format
    for col in ['date_registration', 'date_enrollment', 'date_completed']:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors='coerce', dayfirst=True)

    # Normalise recruitment_status using the shared vocabulary map
    if 'recruitment_status' in df.columns:
        df['recruitment_status'] = (
            df['recruitment_status'].str.strip().str.lower()
            .map(STATUS_MAP)
            # Preserve original value (stripped) for any status not in the map
            .fillna(df['recruitment_status'].str.strip())
        )

    # Cast target_enrollment to nullable integer (Int64 supports NA, int64 does not)
    if 'target_enrollment' in df.columns:
        df['target_enrollment'] = pd.to_numeric(
            df['target_enrollment'], errors='coerce'
        ).astype('Int64')

    # Remove duplicate trial IDs — keep the first occurrence
    df = df.drop_duplicates(subset=['trial_id'], keep='first')

    return df


def upsert(df: pd.DataFrame, table: str = 'fact_trial', pk: str = 'trial_id') -> int:
    """
    Batch-insert rows into the warehouse table, skipping existing rows.

    Returns the number of rows submitted (not the number actually inserted —
    ON CONFLICT DO NOTHING means some may be skipped silently).
    """
    # Keep only columns that exist in the warehouse schema
    df = df[[c for c in df.columns if c in VALID_COLS]]

    # Replace pandas nulls with Python None (psycopg2 compatibility)
    df = df.where(df.notna(), None)

    # Pre-build the list of row dicts to avoid repeated _none_safe() calls in the loop
    rows = [{k: _none_safe(v) for k, v in row.items()} for _, row in df.iterrows()]

    inserted = 0

    with engine.connect() as conn:
        # Extend the per-session statement timeout to 5 minutes
        conn.execute(text("SET LOCAL statement_timeout = '300000'"))

        # Process rows in batches of BATCH_SIZE
        for i in range(0, len(rows), BATCH_SIZE):
            batch = rows[i: i + BATCH_SIZE]

            # Collect only the columns that have at least one non-null value in this batch
            # (plus the PK column which must always be present)
            all_cols = list(dict.fromkeys(
                k for row in batch for k, v in row.items()
                if v is not None or k == pk
            ))

            if not all_cols:
                continue

            # Build parameterised VALUES clause with unique param names per row
            # e.g.  (:trial_id_0, :title_0), (:trial_id_1, :title_1), ...
            value_clauses, params = [], {}
            for j, row in enumerate(batch):
                placeholders = ', '.join(f':{col}_{j}' for col in all_cols)
                value_clauses.append(f'({placeholders})')
                for col in all_cols:
                    params[f'{col}_{j}'] = row.get(col)

            # Execute the batched INSERT with conflict resolution
            sql = text(
                f'INSERT INTO {table} ({", ".join(all_cols)}) '
                f'VALUES {", ".join(value_clauses)} '
                f'ON CONFLICT ({pk}) DO NOTHING'
            )
            conn.execute(sql, params)
            inserted += len(batch)

        # Commit once after all batches — atomic across the entire upsert call
        conn.commit()

    return inserted


def count_in_db(source_prefix: str) -> int:
    """
    Count rows in fact_trial for a given source prefix.
    Used to show DB state before and after injection for verification.

    Parameters
    ----------
    source_prefix : str
        e.g. 'WHO_ICTRP', 'EUCTR', 'ISRCTN', 'EMA'
    """
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT COUNT(*) FROM fact_trial WHERE trial_id LIKE :p"),
            {"p": f"{source_prefix}-%"}   # Matches e.g. "WHO_ICTRP-ACTRN..."
        )
        return result.scalar()


# ==============================================================================
# MAIN — runs when the script is executed directly
# ==============================================================================

print("\n" + "=" * 60)
print("  INJECT MISSING SOURCES INTO fact_trial")
print("=" * 60)

# ── Show current DB state before injection ────────────────────────────────────
print("\nCurrent DB state:")
for prefix in ['WHO_ICTRP', 'EUCTR', 'ISRCTN', 'EMA']:
    print(f"   {prefix:12s}: {count_in_db(prefix):,} rows")


# ==============================================================================
# Source 1: WHO ICTRP
# ==============================================================================
# Loads from the WHO ZIP + any valid who_*.csv files in the raw_data folder.
# Skips files that are HTML error pages (returned by the WHO server during
# the original download).
# ==============================================================================
print("\n── WHO ICTRP ──")
who_zip = 'raw_data/who_ictrp/WHO_ICTRP_IctrpResults.zip'
who_csv = 'raw_data/who_ictrp/WHO_ICTRP_sample.csv'

who_frames = []   # Accumulates DataFrames from all valid WHO files

# ── Load from the main ZIP archive ───────────────────────────────────────────
if os.path.exists(who_zip):
    with zipfile.ZipFile(who_zip) as zf:
        csv_names = [n for n in zf.namelist() if n.endswith('.csv')]
        for name in csv_names:
            with zf.open(name) as f:
                who_frames.append(pd.read_csv(f, dtype=str, encoding='utf-8-sig'))
    print(f"  Loaded {sum(len(d) for d in who_frames)} rows from ZIP")

# ── Load any who_*.csv files that are real data (not HTML error pages) ────────
who_dir = 'raw_data/who_ictrp'
if os.path.isdir(who_dir):
    for fname in os.listdir(who_dir):
        if fname.startswith('who_') and fname.endswith('.csv'):
            fpath = os.path.join(who_dir, fname)
            try:
                # Peek at the first line to detect HTML error pages.
                # Real WHO CSVs start with column headers; error pages start with <!DOCTYPE.
                with open(fpath, 'r', encoding='utf-8', errors='replace') as fh:
                    first_line = fh.readline()
                if '<!DOCTYPE' in first_line or '<html' in first_line.lower():
                    print(f"  Skipping HTML error page: {fname}")
                    continue

                df_w = pd.read_csv(fpath, dtype=str, encoding='utf-8-sig')

                # Only include files that have the expected WHO trial ID column
                if 'TrialID' in df_w.columns or 'trialid' in df_w.columns:
                    who_frames.append(df_w)
                    print(f"  Loaded {len(df_w)} rows from {fname}")

            except Exception as e:
                print(f"  Skipping {fname}: {e}")

# ── Also load the WHO sample CSV if it has more than one data row ─────────────
if os.path.exists(who_csv):
    df_ws = pd.read_csv(who_csv, dtype=str, encoding='utf-8-sig')
    if len(df_ws) > 1:   # Skip if it's just the header + 1 placeholder row
        who_frames.append(df_ws)
        print(f"  Loaded {len(df_ws)} rows from WHO_ICTRP_sample.csv")

# ── Combine all WHO frames and upsert ─────────────────────────────────────────
if who_frames:
    who_raw = pd.concat(who_frames, ignore_index=True)
    who_raw['source'] = 'WHO_ICTRP'
    # Normalise column names before passing to clean()
    who_raw.columns = [c.strip().lower().replace(' ', '_') for c in who_raw.columns]

    who_clean = clean(who_raw, 'WHO_ICTRP')
    if len(who_clean):
        upsert(who_clean)
        print(f"  Inserted up to {len(who_clean)} WHO_ICTRP rows")
    else:
        print("  No valid WHO rows to insert")
else:
    print("  No WHO files found")


# ==============================================================================
# Source 2: ISRCTN
# ==============================================================================
# Loads from the full 27,942-row CSV export.
# ==============================================================================
print("\n── ISRCTN ──")
isrctn_path = 'raw_data/isrctn/ISRCTN_search_results.csv'

if os.path.exists(isrctn_path):
    df_i = pd.read_csv(isrctn_path, dtype=str, encoding='utf-8-sig')
    df_i['source'] = 'ISRCTN'
    print(f"  Read {len(df_i):,} rows")

    isrctn_clean = clean(df_i, 'ISRCTN')
    print(f"  After clean/dedup: {len(isrctn_clean):,} rows")

    upsert(isrctn_clean)
    print(f"  Inserted up to {len(isrctn_clean):,} ISRCTN rows")
else:
    print(f"  File not found: {isrctn_path}")


# ==============================================================================
# Source 3: EMA
# ==============================================================================
# Loads from the Excel file, explicitly targeting the "Clinical Data Index" sheet.
# ==============================================================================
print("\n── EMA ──")
ema_path = 'raw_data/ema/EMA_medicines_index.xlsx'

if os.path.exists(ema_path):
    # Must specify sheet_name — the default (first sheet) is not the data sheet
    df_e = pd.read_excel(ema_path, sheet_name='Clinical Data Index', dtype=str)
    df_e['source'] = 'EMA'
    print(f"  Read {len(df_e):,} rows")

    ema_clean = clean(df_e, 'EMA')
    print(f"  After clean/dedup: {len(ema_clean):,} rows")

    upsert(ema_clean)
    print(f"  Inserted up to {len(ema_clean):,} EMA rows")
else:
    print(f"  File not found: {ema_path}")


# ── Show DB state after injection ─────────────────────────────────────────────
print("\n" + "=" * 60)
print("DB state AFTER injection:")
total = 0
for prefix in ['WHO_ICTRP', 'EUCTR', 'ISRCTN', 'EMA']:
    n = count_in_db(prefix)
    total += n
    print(f"   {prefix:12s}: {n:,} rows")
print(f"   {'TOTAL':12s}: {total:,} rows")
print("=" * 60 + "\n")

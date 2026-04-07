# =============================================================================
# src/clean.py
# =============================================================================
# Shared data-cleaning and normalisation logic for all four data sources.
#
# WHY THIS FILE EXISTS:
#   Each registry (WHO, EUCTR, ISRCTN, EMA) uses different column names for
#   the same concepts. For example, the primary trial ID is called:
#       WHO     → 'trialid'
#       EUCTR   → 'id'
#       ISRCTN  → 'isrctn'
#       EMA     → 'product_number'
#   Before this fix, clean() never renamed these columns, so 'trial_id' was
#   always null and Supabase rejected every row (NOT NULL constraint on PK).
#
# THE FIX:
#   SOURCE_FIELD_MAP declares the canonical→source column mapping for each
#   registry. clean() looks up the source, renames columns into the warehouse
#   schema, then prefixes each trial_id with the source name (e.g.
#   "WHO_ICTRP-ACTRN12621000034820") to ensure global uniqueness across all
#   registries.
# =============================================================================

import pandas as pd


# ── Null-value sentinels ───────────────────────────────────────────────────────
# These string values all represent "no data" in the source files.
# They will all be replaced with pandas NA so downstream logic only needs
# to check pd.isna() rather than testing each string variant.
NULL_VALS = ['', 'n/a', 'N/A', 'unknown', 'Unknown', 'nan', 'None', 'none', '-']


# ── Recruitment status normalisation map ──────────────────────────────────────
# Each registry uses its own vocabulary for trial status.
# This maps lowercase source values → the canonical warehouse vocabulary.
# Values not found in this map are left as-is (see .fillna() call below).
STATUS_MAP = {
    'ongoing':                'Recruiting',
    'active, not recruiting': 'Active Not Recruiting',
    'completed':              'Completed',
    'terminated':             'Terminated',
    'suspended':              'Suspended',
    'recruiting':             'Recruiting',
    'not recruiting':         'Active Not Recruiting',
}


# ── Source-to-warehouse column mapping ────────────────────────────────────────
# Structure:  { source_name: { warehouse_col: source_col, ... } }
#
# Only columns that differ by source need to be listed here. Columns that
# already match the warehouse schema (e.g. 'phase') are passed through as-is.
#
# Notes:
#   - WHO has a typo in its source data: 'date_enrollement' (double 'e').
#   - EUCTR's 'reference_number' is a string like "EMEA/508780/2008" and
#     cannot map to source_id because that column is INTEGER in Supabase.
#   - EMA's 'therapeutic_area' maps to 'condition' in the warehouse schema.
SOURCE_FIELD_MAP = {
    'WHO_ICTRP': {
        'trial_id':          'trialid',
        'title':             'public_title',
        'country':           'countries',
        'target_enrollment': 'target_size',
        'date_enrollment':   'date_enrollement',   # WHO typo in source data
        'date_completed':    'results_date_completed',
    },
    'EUCTR': {
        'trial_id': 'id',
        'title':    'name',
        # 'reference_number' intentionally excluded (string, not mappable to INTEGER source_id)
    },
    'ISRCTN': {
        'trial_id':          'isrctn',
        'title':             'title',
        'country':           'country_of_recruitment',
        'date_enrollment':   'date_of_first_enrolment',
        'date_completed':    'completion_date',
        'target_enrollment': 'target_number_of_participants',
    },
    'EMA': {
        'trial_id':     'product_number',
        'title':        'medicine_name',
        # 'reference_number' intentionally excluded (string, not mappable to INTEGER source_id)
        'condition':    'therapeutic_area',
        'intervention': 'active_substance',
    },
}


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """
    Normalise a raw source DataFrame into the warehouse column schema.

    Steps performed (in order):
      1. Lowercase + underscore all column names
      2. Replace null-sentinel strings with pandas NA
      3. Detect the data source from the 'source' column
      4. Rename source-specific columns to their warehouse equivalents
      5. Ensure trial_id exists and add a source prefix for global uniqueness
      6. Drop rows where trial_id is still null (cannot insert without a PK)
      7. Parse date columns to datetime
      8. Normalise recruitment_status vocabulary
      9. Cast target_enrollment to nullable integer
     10. Deduplicate on trial_id

    Parameters
    ----------
    df : pd.DataFrame
        Raw DataFrame as returned by any ingest_*.py module.
        Must contain a 'source' column set by the ingestor.

    Returns
    -------
    pd.DataFrame
        Cleaned DataFrame ready to be passed to upsert().
    """

    # Work on a copy — never mutate the caller's DataFrame
    df = df.copy()

    # ── Step 1: Normalise column names ────────────────────────────────────────
    # Strip whitespace, lowercase, replace spaces with underscores.
    # e.g. "Public Title" → "public_title"
    df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

    # ── Step 2: Replace null sentinels ────────────────────────────────────────
    # Convert all known "empty" strings to pandas NA so we can use .isna()
    # uniformly throughout the rest of this function.
    df.replace(NULL_VALS, pd.NA, inplace=True)

    # ── Step 3: Detect data source ────────────────────────────────────────────
    # Each ingestor tags its DataFrame with a 'source' column before calling
    # clean(). We read the first row's value to look up the field map.
    source = df['source'].iloc[0] if 'source' in df.columns and len(df) > 0 else None
    field_map = SOURCE_FIELD_MAP.get(source, {})

    # ── Step 4: Rename source columns → warehouse column names ────────────────
    # Invert the map (warehouse_col → source_col) to get (source_col → warehouse_col),
    # then only keep entries where the source column actually exists in the DataFrame.
    rename = {v: k for k, v in field_map.items() if v in df.columns}
    df = df.rename(columns=rename)

    # ── Step 5: Ensure trial_id and add source prefix ─────────────────────────
    # If the column still doesn't exist after renaming (e.g. unknown source),
    # create it as all-NA so the dropna step below removes all rows cleanly.
    if 'trial_id' not in df.columns or df['trial_id'].isna().all():
        df['trial_id'] = pd.NA

    # Prefix every non-null ID with the source name to guarantee uniqueness
    # across registries when all rows live in the same fact_trial table.
    # Examples:
    #   WHO_ICTRP-ACTRN12621000034820
    #   EUCTR-2017-003411-40
    #   ISRCTN-ISRCTN10376975
    #   EMA-EMEA/H/C/000001
    if source:
        df['trial_id'] = df['trial_id'].apply(
            lambda x: f"{source}-{x}" if pd.notna(x) else pd.NA
        )

    # ── Step 6: Drop rows with null trial_id ─────────────────────────────────
    # Supabase has a NOT NULL constraint on trial_id (it is the primary key).
    # Any row without a valid ID cannot be inserted and must be discarded.
    before = len(df)
    df = df.dropna(subset=['trial_id'])
    dropped = before - len(df)
    if dropped > 0:
        print(f"  [clean] Dropped {dropped} rows with null trial_id")

    # ── Step 7: Parse date columns ────────────────────────────────────────────
    # Convert date strings to proper datetime objects.
    # errors='coerce' turns unparseable strings into NaT instead of raising.
    # dayfirst=True handles the European date format (DD/MM/YYYY) used by
    # several registries.
    for col in ['date_registration', 'date_enrollment', 'date_completed']:
        if col in df.columns:
            df[col] = pd.to_datetime(df[col], errors='coerce', dayfirst=True)

    # ── Step 8: Normalise recruitment_status ──────────────────────────────────
    # Strip whitespace, lowercase, then map to canonical vocabulary.
    # Values not in STATUS_MAP are preserved as-is via fillna().
    if 'recruitment_status' in df.columns:
        df['recruitment_status'] = (
            df['recruitment_status']
            .str.strip()
            .str.lower()
            .map(STATUS_MAP)
            # Keep original value (stripped) for any status not in the map
            .fillna(df['recruitment_status'].str.strip())
        )

    # ── Step 9: Cast target_enrollment to integer ─────────────────────────────
    # Source data may contain strings like "120" or "N/A".
    # pd.to_numeric converts valid numbers; errors='coerce' turns the rest to NA.
    # Int64 (capital I) is the nullable integer type — it supports NA unlike int64.
    if 'target_enrollment' in df.columns:
        df['target_enrollment'] = pd.to_numeric(
            df['target_enrollment'], errors='coerce'
        ).astype('Int64')

    # ── Step 10: Deduplicate ──────────────────────────────────────────────────
    # Keep the first occurrence of each trial_id in case the source data
    # contains duplicate entries for the same trial.
    df = df.drop_duplicates(subset=['trial_id'], keep='first')

    return df

# =============================================================================
# src/ingest_who.py
# =============================================================================
# Ingests clinical trial records from the WHO International Clinical Trials
# Registry Platform (WHO ICTRP).
# =============================================================================

import pandas as pd
import zipfile   # Standard library — reads .zip archives without extraction
import io        # Standard library — used for in-memory byte streams


def ingest_who(filepath: str) -> pd.DataFrame:
    """
    Load WHO ICTRP trial records from a ZIP archive or plain CSV.

    The WHO exports data as a ZIP file containing a single CSV inside.
    This function handles both cases transparently based on the file extension.

    Parameters
    ----------
    filepath : str
        Path to either:
          - WHO_ICTRP_IctrpResults.zip  (recommended — contains the real data)
          - A plain .csv file           (fallback for smaller manual exports)

    Returns
    -------
    pd.DataFrame
        Raw DataFrame with all columns as strings and a 'source' tag column
        set to 'WHO_ICTRP'. Column names are normalised to lowercase_with_underscores.
    """

    if filepath.endswith('.zip'):
        # ── ZIP path: open the archive and find the CSV inside ────────────────
        with zipfile.ZipFile(filepath, 'r') as zf:

            # List all files in the ZIP and filter to only .csv files
            # (the ZIP may contain other files like metadata or READMEs)
            csv_names = [n for n in zf.namelist() if n.endswith('.csv')]

            # Guard: if the ZIP contains no CSV at all, raise a clear error
            if not csv_names:
                raise FileNotFoundError(f"No CSV found inside {filepath}")

            # Open the first CSV found (should be IctrpResults.csv) as a
            # binary stream and read it directly into pandas — no extraction needed
            with zf.open(csv_names[0]) as f:
                # dtype=str: read every column as a string to avoid pandas
                # incorrectly inferring types (e.g. trial IDs parsed as floats)
                # encoding='utf-8-sig': handles the optional BOM (Byte Order Mark)
                # that WHO adds to the start of the CSV
                df = pd.read_csv(f, dtype=str, encoding='utf-8-sig')

    else:
        # ── Plain CSV fallback ────────────────────────────────────────────────
        # Used when a smaller manual export or sample file is provided.
        df = pd.read_csv(filepath, dtype=str, encoding='utf-8-sig')

    # ── Normalise column names ─────────────────────────────────────────────────
    # Strip surrounding whitespace, lowercase everything, replace spaces with
    # underscores so column names are consistent across all sources.
    # e.g. "Public Title" → "public_title",  "TrialID" → "trialid"
    df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

    # ── Tag with source identifier ─────────────────────────────────────────────
    # clean.py uses this value to look up the correct column rename map and to
    # prefix trial IDs (e.g. "WHO_ICTRP-ACTRN12621000034820").
    df['source'] = 'WHO_ICTRP'

    return df

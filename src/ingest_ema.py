# =============================================================================
# src/ingest_ema.py
# =============================================================================
# Ingests clinical trial / medicines data from the European Medicines Agency
# (EMA) medicines index.
# =============================================================================

import pandas as pd


def ingest_ema(filepath: str) -> pd.DataFrame:
    """
    Load EMA medicines index from an Excel file or CSV fallback.

    Parameters
    ----------
    filepath : str
        Path to the EMA data file.
        Recommended: 'raw_data/ema/EMA_medicines_index.xlsx'  (~5,000 rows)
        Fallback:    any .csv export from the EMA clinical data portal

    Returns
    -------
    pd.DataFrame
        Raw DataFrame with all columns as strings and a 'source' column
        set to 'EMA'. Column names are normalised to lowercase_with_underscores.
    """

    if filepath.endswith('.xlsx') or filepath.endswith('.xls'):
        # ── Excel path: read the specific sheet that holds the real data ──────
        df = pd.read_excel(
            filepath,
            # Must specify the sheet name explicitly.
            # Without this, pandas reads the first sheet, which may be a
            # summary/cover page rather than the actual data.
            sheet_name='Clinical Data Index',
            # Read all columns as strings to prevent type inference issues
            # (e.g. product numbers like "000001" being read as integer 1)
            dtype=str
        )
    else:
        # ── CSV fallback: for smaller manual exports or partial data pulls ────
        df = pd.read_csv(filepath, dtype=str, encoding='utf-8-sig')

    # Normalise column names: strip whitespace, lowercase, replace spaces.
    # e.g. "Medicine Name" → "medicine_name",  "Active Substance" → "active_substance"
    df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

    # Tag with source so clean.py can look up the EMA field map and prefix
    # trial IDs as "EMA-EMEA/H/C/000001", etc.
    df['source'] = 'EMA'

    return df

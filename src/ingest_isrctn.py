# =============================================================================
# src/ingest_isrctn.py
# =============================================================================
# Ingests clinical trial records from the ISRCTN Registry (UK).
# =============================================================================

import pandas as pd


def ingest_isrctn(filepath: str) -> pd.DataFrame:
    """
    Load ISRCTN trial records from a CSV export.

    Parameters
    ----------
    filepath : str
        Path to the ISRCTN CSV file.
        For the full dataset: 'raw_data/isrctn/ISRCTN_search_results.csv'
        This file contains 27,942 trial records.

    Returns
    -------
    pd.DataFrame
        Raw DataFrame with all columns as strings and a 'source' column
        set to 'ISRCTN'. Column names are normalised to lowercase_with_underscores.
    """

    # Read the CSV with all columns as strings to avoid type inference issues
    # (e.g. participant counts being read as floats, IDs losing leading zeros).
    # encoding='utf-8-sig' handles the BOM character that Excel-generated CSVs
    # often add to the start of the file.
    df = pd.read_csv(filepath, dtype=str, encoding='utf-8-sig')

    # Normalise column names: strip whitespace, lowercase, underscores.
    # e.g. "Country of Recruitment" → "country_of_recruitment"
    df.columns = [c.strip().lower().replace(' ', '_') for c in df.columns]

    # Tag with source so clean.py can look up the ISRCTN field map and prefix
    # trial IDs as "ISRCTN-ISRCTN10376975", etc.
    df['source'] = 'ISRCTN'

    return df

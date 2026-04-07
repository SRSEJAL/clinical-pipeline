# =============================================================================
# src/ingest_euctr.py
# =============================================================================
# Ingests clinical trial records from the EU Clinical Trials Register (EUCTR).
# =============================================================================

import json                              # Standard library — parses JSON files
import xml.etree.ElementTree as ET      # Standard library — parses XML files
import pandas as pd
import os
import zipfile


def ingest_euctr(path: str) -> pd.DataFrame:
    """
    Load EUCTR trial records from a JSON file or a folder of XML files.

    Parameters
    ----------
    path : str
        Either:
          - Path to documents_all_en_only_en.json  (recommended, 68,868 records)
          - Path to a folder containing EUCTR_trials_xml.zip (fallback, ~11 records)

    Returns
    -------
    pd.DataFrame
        Raw DataFrame with a 'source' column set to 'EUCTR'.

    Raises
    ------
    ValueError
        If path is neither a .json file nor a directory.
    """

    if path.endswith('.json'):
        # ── Primary path: read from the large JSON export ─────────────────────

        # Open and parse the JSON file.
        # The full file is ~32MB — json.load() reads it entirely into memory,
        # which is fine for this size but worth noting for very large updates.
        with open(path, 'r', encoding='utf-8') as f:
            payload = json.load(f)

        # The JSON structure is:
        #   { "meta": { "total": 68868, ... }, "data": [ {...}, {...}, ... ] }
        # We want only the "data" list. If the top-level value is not a dict
        # (e.g. just a bare list), use it directly as the records.
        records = payload.get('data', payload) if isinstance(payload, dict) else payload

        # Convert the list of record dicts into a DataFrame
        df = pd.DataFrame(records)

    elif os.path.isdir(path):
        # ── Fallback path: extract XMLs from ZIP and parse them ───────────────
        # This branch handles the smaller EUCTR_trials_xml.zip sample.
        # It produces only ~11 records and is mainly useful for testing.

        zip_path = os.path.join(path, 'EUCTR_trials_xml.zip')
        records = []

        if os.path.exists(zip_path):
            with zipfile.ZipFile(zip_path, 'r') as zf:
                # Find all .xml files inside the ZIP archive
                xml_files = [n for n in zf.namelist() if n.endswith('.xml')]

                for name in xml_files:
                    with zf.open(name) as xf:
                        # Parse the XML tree from the in-memory byte stream
                        tree = ET.parse(xf)
                        root = tree.getroot()

                        # Flatten all XML elements into a single dict:
                        # each element tag becomes a column key, its text the value.
                        # Elements without text content (e.g. parent nodes) are skipped.
                        rec = {}
                        for child in root.iter():
                            if child.text and child.text.strip():
                                rec[child.tag] = child.text.strip()

                        records.append(rec)

        # Build a DataFrame from the list of flattened XML dicts.
        # Columns will be whatever tags were present in the XML.
        df = pd.DataFrame(records)

    else:
        # Neither a .json file nor a directory — surface a clear error message
        raise ValueError(f"ingest_euctr: expected a .json file or folder, got: {path}")

    # ── Tag with source identifier ─────────────────────────────────────────────
    # clean.py uses this to look up the EUCTR column rename map and to
    # prefix trial IDs (e.g. "EUCTR-2017-003411-40").
    df['source'] = 'EUCTR'

    return df

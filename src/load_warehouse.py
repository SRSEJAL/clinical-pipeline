# =============================================================================
# src/load_warehouse.py
# =============================================================================
# Loads a cleaned DataFrame into the Supabase PostgreSQL warehouse table
# (fact_trial) using a batched, idempotent upsert strategy.
#
# Key design decisions:
#
#   1. BATCHING (BATCH_SIZE = 500)
#      Inserting tens of thousands of rows in a single SQL statement would hit
#      PostgreSQL's parameter limit and Supabase's statement_timeout. Splitting
#      into batches of 500 rows keeps each statement small and fast.
#
#   2. ON CONFLICT DO NOTHING
#      The pipeline can be re-run safely. If a trial_id already exists in the
#      table, the INSERT is silently skipped — no duplicates, no errors.
#
#   3. DYNAMIC COLUMN SELECTION PER BATCH
#      Different sources provide different columns (e.g. EMA has no 'phase',
#      WHO has no 'intervention'). Each batch's INSERT statement is built from
#      only the non-null columns present in that batch, so we never try to
#      insert a column that has no data.
#
#   4. NULL SAFETY
#      pandas uses its own NA/NaT/NaN types which psycopg2 does not understand.
#      _none_safe() converts all pandas nulls to Python None before building
#      the parameter dict that SQLAlchemy passes to psycopg2.
# =============================================================================

import os
import pandas as pd
from pathlib import Path
from sqlalchemy import create_engine, text
from dotenv import load_dotenv


# ── Database connection setup ─────────────────────────────────────────────────
# Load the DATABASE_URL from the .env file located at the project root
# (one directory above this src/ folder).
load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / '.env')

DB_URL = os.getenv('DATABASE_URL')
if not DB_URL:
    # Fail immediately at import time rather than silently during upsert()
    raise ValueError('DATABASE_URL not found in .env file')

# Create a SQLAlchemy engine. The engine manages a connection pool; we will
# call engine.connect() inside upsert() each time we need a connection.
engine = create_engine(DB_URL)


# ── Warehouse schema columns ──────────────────────────────────────────────────
# Only these columns exist in the fact_trial table in Supabase.
# Any column in the cleaned DataFrame that is NOT in this list is silently
# dropped before the INSERT — this prevents SQL errors if a source adds extra
# columns that the schema doesn't know about.
VALID_COLS = [
    'trial_id',           # TEXT PRIMARY KEY — globally unique, source-prefixed
    'source_id',          # INTEGER FK → dim_source
    'sponsor_id',         # INTEGER FK → dim_sponsor
    'title',              # TEXT — trial title or medicine name
    'condition',          # TEXT — medical condition being studied
    'condition_icd10',    # TEXT — ICD-10 classification code
    'intervention',       # TEXT — drug or treatment being tested
    'phase',              # TEXT — trial phase (I, II, III, IV)
    'recruitment_status', # TEXT — normalised by clean.py
    'country',            # TEXT — country of recruitment
    'date_registration',  # DATE — when the trial was registered
    'date_enrollment',    # DATE — when enrollment opened
    'date_completed',     # DATE — actual or expected completion date
    'target_enrollment',  # INTEGER — planned number of participants
]

# Number of rows per INSERT statement.
# 500 is a safe default: small enough to stay under PostgreSQL parameter limits
# (~32,767 parameters per statement), large enough to be efficient.
BATCH_SIZE = 500


# ── Helper: null conversion ───────────────────────────────────────────────────

def _none_safe(val):
    """
    Convert any pandas null type (NA, NaN, NaT) to Python None.

    psycopg2 (the PostgreSQL driver used by SQLAlchemy) does not recognise
    pandas NA/NaT as SQL NULL — it would raise a TypeError or insert a
    string representation instead. Python None is the only type psycopg2
    reliably converts to SQL NULL.

    Parameters
    ----------
    val : any
        A single cell value from the DataFrame.

    Returns
    -------
    None if val is any pandas null type, otherwise val unchanged.
    """
    if val is None:
        return None
    try:
        # pd.isna() returns True for float NaN, pandas NA, numpy NaN, and NaT.
        # It raises TypeError for some types (e.g. lists), hence the try/except.
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    return val


# ── Main upsert function ──────────────────────────────────────────────────────

def upsert(df: pd.DataFrame, table: str, pk: str = 'trial_id'):
    """
    Insert rows from a cleaned DataFrame into a PostgreSQL table.

    Uses INSERT ... ON CONFLICT (pk) DO NOTHING so the function is idempotent:
    existing rows are skipped, new rows are inserted, no row is ever updated.

    Parameters
    ----------
    df : pd.DataFrame
        Cleaned DataFrame from clean.py. Must contain a column matching `pk`.
    table : str
        Target table name in the database (e.g. 'fact_trial').
    pk : str
        Name of the primary key column used for conflict detection.
        Defaults to 'trial_id'.
    """

    # ── Filter to only warehouse-known columns ────────────────────────────────
    # Drop any extra columns the source may have added (e.g. 'source', 'raw_id').
    # This prevents "column does not exist" errors on the INSERT.
    df = df[[c for c in df.columns if c in VALID_COLS]]

    # ── Convert pandas nulls to Python None ──────────────────────────────────
    # df.where(condition, other): keeps values where condition is True, replaces
    # with `other` where False. df.notna() is True for real values, False for nulls.
    # So nulls → None (Python object, not pandas NA).
    df = df.where(df.notna(), None)

    # ── Build a list of clean row dicts once ──────────────────────────────────
    # Pre-building this list avoids calling _none_safe() inside the batch loop
    # for every row × every column, which would be slow for large DataFrames.
    rows = [
        {k: _none_safe(v) for k, v in row.items()}
        for _, row in df.iterrows()
    ]

    # ── Open a single database connection for all batches ─────────────────────
    with engine.connect() as conn:

        # Extend the statement timeout to 5 minutes for this session.
        # Supabase enforces a short default timeout; large batches may exceed it
        # without this override.
        conn.execute(text("SET LOCAL statement_timeout = '300000'"))  # 300,000ms = 5min

        # ── Process rows in batches ───────────────────────────────────────────
        for i in range(0, len(rows), BATCH_SIZE):
            batch = rows[i: i + BATCH_SIZE]

            # ── Determine which columns to include in this batch's INSERT ─────
            # We use only columns that have at least one non-null value in
            # this batch (plus the PK which is always required).
            # dict.fromkeys() preserves insertion order and deduplicates.
            all_cols = list(dict.fromkeys(
                k for row in batch for k, v in row.items()
                if v is not None or k == pk  # Always include the PK column
            ))

            # Skip batches where no columns survived (edge case: all-null rows)
            if not all_cols:
                continue

            # ── Build the parameterised VALUES clause ─────────────────────────
            # SQLAlchemy uses :param_name syntax for named bind parameters.
            # We append the row index `j` to each parameter name to make them
            # unique across rows within the same statement.
            # e.g. for row 0: :trial_id_0, :title_0, :country_0
            #      for row 1: :trial_id_1, :title_1, :country_1
            value_clauses = []  # List of "(: param_a_0, :param_b_0)" strings
            params = {}          # Dict of { 'param_a_0': value, ... }

            for j, row in enumerate(batch):
                # Build the placeholder tuple for this row: (:col_j, :col_j, ...)
                placeholders = ', '.join(f':{col}_{j}' for col in all_cols)
                value_clauses.append(f'({placeholders})')

                # Add each column's value to the params dict under its unique key
                for col in all_cols:
                    params[f'{col}_{j}'] = row.get(col)

            # ── Assemble and execute the INSERT statement ─────────────────────
            # Final SQL looks like:
            #   INSERT INTO fact_trial (trial_id, title, country, ...)
            #   VALUES (:trial_id_0, :title_0, :country_0, ...),
            #          (:trial_id_1, :title_1, :country_1, ...)
            #   ON CONFLICT (trial_id) DO NOTHING
            sql = text(
                f'INSERT INTO {table} ({", ".join(all_cols)}) '
                f'VALUES {", ".join(value_clauses)} '
                f'ON CONFLICT ({pk}) DO NOTHING'
            )
            conn.execute(sql, params)

        # Commit all batches in one transaction.
        # Placing commit() outside the batch loop means either all batches
        # succeed or none are saved (atomicity across the full upsert call).
        conn.commit()

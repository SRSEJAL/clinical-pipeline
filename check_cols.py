# =============================================================================
# check_cols.py
# =============================================================================
# Utility script: inspects the column names in the fact_trial table by
# querying the PostgreSQL information_schema.
#
# Run this to verify what columns Supabase actually has — useful when
# debugging column mismatch errors between the pipeline and the DB schema.
#
# Usage:
#   cd clinical_pipeline
#   python check_cols.py
#
# Output example:
#   ('trial_id', 'text')
#   ('title', 'text')
#   ('country', 'text')
#   ...
# =============================================================================

import psycopg2   # PostgreSQL driver — connects directly without SQLAlchemy

# ── Connect to the Supabase PostgreSQL database ───────────────────────────────
# Uses a direct psycopg2 connection (no SQLAlchemy) since this is a lightweight
# diagnostic script that doesn't need the full ORM stack.
conn = psycopg2.connect(
    'postgresql://postgres:PASSWORD@db.YOURPROJECT.supabase.co:5432/postgres'
    # NOTE: In production, load this from .env rather than hardcoding credentials.
)

cur = conn.cursor()

# ── Query the information_schema for fact_trial column definitions ─────────────
# information_schema.columns is a standard PostgreSQL view that lists every
# column in every table. We filter to just the fact_trial table.
cur.execute(
    "SELECT column_name, data_type "
    "FROM information_schema.columns "
    "WHERE table_name='fact_trial'"
)

# Print each (column_name, data_type) pair — e.g. ('trial_id', 'text')
for row in cur.fetchall():
    print(row)

# Always close the connection when done to release the DB connection slot
conn.close()

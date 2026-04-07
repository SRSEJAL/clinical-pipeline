# =============================================================================
# check_dims.py
# =============================================================================
# Utility script: inspects the dimension lookup tables (dim_source, dim_sponsor)
# to verify their contents are populated correctly.
#
# The fact_trial table has foreign key columns source_id and sponsor_id that
# reference these dimension tables. If the dimension tables are empty, FK
# lookups return NULL and JOIN queries produce no results.
#
# Run this after the initial DB setup or after adding new data sources/sponsors.
#
# Usage:
#   cd clinical_pipeline
#   python check_dims.py
#
# Output example:
#   dim_source: [(1, 'WHO_ICTRP'), (2, 'EUCTR'), (3, 'ISRCTN'), (4, 'EMA')]
#   dim_sponsor: [(1, 'Pfizer'), (2, 'GSK'), ...]
# =============================================================================

import psycopg2   # Direct PostgreSQL driver — no SQLAlchemy needed for simple reads

# ── Connect to the Supabase PostgreSQL database ───────────────────────────────
conn = psycopg2.connect(
    'postgresql://postgres:PASSWORD@db.YOURPROJECT.supabase.co:5432/postgres'
    # NOTE: In production, load this from .env rather than hardcoding credentials.
)

cur = conn.cursor()

# ── Query dim_source ──────────────────────────────────────────────────────────
# dim_source maps integer IDs → registry names (e.g. 1 → 'WHO_ICTRP').
# fact_trial.source_id is a FK to this table.
cur.execute("SELECT * FROM dim_source")
print("dim_source:", cur.fetchall())

# ── Query dim_sponsor ─────────────────────────────────────────────────────────
# dim_sponsor maps integer IDs → sponsor/organisation names.
# fact_trial.sponsor_id is a FK to this table.
cur.execute("SELECT * FROM dim_sponsor")
print("dim_sponsor:", cur.fetchall())

# Release the connection back to the pool
conn.close()

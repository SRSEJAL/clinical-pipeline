# =============================================================================
# test_connection.py
# =============================================================================
# Minimal connectivity test for the Supabase PostgreSQL database.
#
# Run this first to confirm that your DATABASE_URL is correct and reachable
# before running the full pipeline. If this script fails, the pipeline will
# also fail at the load stage.
#
# Usage:
#   cd clinical_pipeline
#   python test_connection.py
#
# Expected output (success):
#   WHO_ICTRP
#   EUCTR
#   ISRCTN
#   EMA
#
# If you see a connection error, check:
#   - DATABASE_URL is set correctly in .env
#   - Your IP is allowed in Supabase's network settings
#   - The database password hasn't been rotated
# =============================================================================

from sqlalchemy import create_engine, text

# ── Build the database engine ─────────────────────────────────────────────────
# In production this should load from .env (as load_warehouse.py does).
# This script hardcodes the URL for quick one-off connectivity testing.
url = 'postgresql://postgres:PASSWORD@db.YOURPROJECT.supabase.co:5432/postgres'
engine = create_engine(url)

# ── Test query: list all registered data sources ──────────────────────────────
# dim_source is a small lookup table; if we can read it, the connection works
# and the schema is in place.
with engine.connect() as conn:
    rows = conn.execute(text('SELECT source_name FROM dim_source'))
    for row in rows:
        print(row[0])   # Prints each source name on its own line

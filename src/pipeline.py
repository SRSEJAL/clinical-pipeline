# =============================================================================
# src/pipeline.py
# =============================================================================
# Entry point for the clinical trial ETL pipeline.
#
# Orchestration order:
#   1. Ingest  — pull raw trial records from a data source (WHO ICTRP here)
#   2. Clean   — normalise column names, fix IDs, parse dates, deduplicate
#   3. Load    — upsert cleaned rows into the Supabase fact_trial table
#
# To run:
#   cd clinical_pipeline/src
#   python pipeline.py
# =============================================================================

# Import the three pipeline stages from their respective modules
from ingest_who import ingest_who          # Reads WHO ICTRP data (ZIP or CSV)
from clean import clean_data               # Normalises the raw DataFrame
from load_warehouse import upsert          # Batched upsert into PostgreSQL


def run_pipeline():
    """
    Execute the full ETL pipeline in three steps:
      1. Ingest raw WHO ICTRP data
      2. Clean and normalise it
      3. Upsert into the fact_trial warehouse table
    """

    # ── Step 1: Ingest ────────────────────────────────────────────────────────
    # ingest_who() returns a raw pandas DataFrame with all columns as strings.
    # The filepath to the WHO ZIP/CSV is defined inside ingest_who.py.
    raw_df = ingest_who()
    print(f"Loaded {len(raw_df)} rows from ingest_who")

    # ── Step 2: Clean ─────────────────────────────────────────────────────────
    # clean_data() normalises column names, maps source-specific ID fields to
    # trial_id, parses dates, standardises recruitment_status, and deduplicates.
    clean_df = clean_data(raw_df)
    print(f"Cleaned data: {len(clean_df)} rows")

    # ── Step 3: Load ──────────────────────────────────────────────────────────
    # upsert() inserts rows in batches of 500 using ON CONFLICT DO NOTHING,
    # so the pipeline is safe to re-run without creating duplicates.
    upsert(clean_df, "fact_trial")

    print("Pipeline complete!")


# Only execute when this file is run directly (not when imported as a module)
if __name__ == "__main__":
    run_pipeline()

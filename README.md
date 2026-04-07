# Clinical Trial Data Pipeline

A Python ETL pipeline that ingests clinical trial data from four public registries, cleans it, and loads it into a Supabase PostgreSQL data warehouse.

## Data Sources

| Source | Description | Format |
|--------|-------------|--------|
| **WHO ICTRP** | WHO International Clinical Trials Registry Platform | CSV (inside ZIP) |
| **EUCTR** | EU Clinical Trials Register | JSON + XML ZIP |
| **ISRCTN** | ISRCTN Registry (UK) | CSV |
| **EMA** | European Medicines Agency medicines index | XLSX |

## Project Structure

```
clinical_pipeline/
├── src/
│   ├── pipeline.py          # Orchestrator — runs the full ETL
│   ├── clean.py             # Data normalisation & deduplication
│   ├── ingest_who.py        # WHO ICTRP ingestion
│   ├── ingest_euctr.py      # EUCTR ingestion
│   ├── ingest_isrctn.py     # ISRCTN ingestion
│   ├── ingest_ema.py        # EMA ingestion
│   └── load_warehouse.py    # Upsert to Supabase (batched INSERT ... ON CONFLICT)
├── raw_data/                # Place downloaded source files here (see below)
│   ├── ema/
│   ├── euctr/
│   ├── isrctn/
│   └── who_ictrp/
├── download_data.py         # Helper to download raw data files
├── check_cols.py            # Utility: inspect column names of a source file
├── check_dims.py            # Utility: check row/col dimensions
├── inject_missing.py        # One-off script to backfill missing rows
├── test_connection.py       # Quick DB connectivity test
├── requirements.txt
└── .env.example             # Copy to .env and fill in credentials
```

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env and set your DATABASE_URL
```

### 3. Download raw data

Place source files into `raw_data/`:

- `raw_data/who_ictrp/WHO_ICTRP_IctrpResults.zip`
- `raw_data/euctr/documents_all_en_only_en.json`
- `raw_data/euctr/EUCTR_trials_xml.zip`
- `raw_data/isrctn/ISRCTN_search_results.csv`
- `raw_data/ema/EMA_medicines_index.xlsx`

Or run the download helper:

```bash
python download_data.py
```

### 4. Run the pipeline

```bash
cd src
python pipeline.py
```

## Warehouse Schema

The pipeline targets a `fact_trial` table with these columns:

| Column | Type | Description |
|--------|------|-------------|
| `trial_id` | TEXT (PK) | Prefixed unique ID, e.g. `WHO_ICTRP-ACTRN123...` |
| `source_id` | INTEGER | Numeric source identifier |
| `sponsor_id` | INTEGER | Sponsor FK |
| `title` | TEXT | Trial title |
| `condition` | TEXT | Medical condition |
| `condition_icd10` | TEXT | ICD-10 code |
| `intervention` | TEXT | Drug / intervention |
| `phase` | TEXT | Trial phase |
| `recruitment_status` | TEXT | Normalised status |
| `country` | TEXT | Country of recruitment |
| `date_registration` | DATE | |
| `date_enrollment` | DATE | |
| `date_completed` | DATE | |
| `target_enrollment` | INTEGER | Planned participant count |

Upserts use `ON CONFLICT (trial_id) DO NOTHING` — safe to re-run.

## Key Design Decisions

- **Source-prefixed IDs**: Each `trial_id` is prefixed with its source (e.g. `WHO_ICTRP-`, `EUCTR-`) to guarantee global uniqueness across registries.
- **Batched upserts**: Records are inserted in batches of 500 to avoid statement timeouts.
- **Null-safe cleaning**: Rows missing a `trial_id` are dropped before load; all other columns are nullable.

## Environment Variables

| Variable | Description |
|----------|-------------|
| `DATABASE_URL` | PostgreSQL connection string |

## Requirements

- Python 3.9+
- PostgreSQL / Supabase database
- See `requirements.txt` for Python packages

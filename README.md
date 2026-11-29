# ER Wait Watch NYC

Tracks how long patients wait in emergency departments at every NYC hospital, release by release, using public CMS data.

> Status: in progress. Extract and load ledger are working (first release pulled: 2026-10-19, 5,312 NY rows). Historical releases and the SQL models are next.

## About me

I'm Greg Grunewald, a data analyst in Brooklyn with about five years in healthcare operations. As Technical Lead on my capstone, I designed and built a HIPAA-compliant, event-driven pipeline on GCP. This project carries the same ideas into a public pipeline anyone can run.

## The problem

CMS publishes median ER wait times (measure OP-18b) for every US hospital, but each quarterly release is a snapshot. To see whether a hospital is getting better or worse, or where it ranks among NYC peers, you have to download and line up several releases by hand.

## Who it's for

Quality analysts at NYC hospitals who report ED throughput to leadership. What they need in one line: how much their median ED time moved since the last release, and where they rank among NYC hospitals.

## How it works

Built so far:

1. **Extract** (`extract/fetch_releases.py`) pulls every New York row from the CMS dataset *Timely and Effective Care - Hospital*, 500 rows per page, and saves it unchanged to `data/raw/<release_date>/` as timestamped JSON. Each file carries metadata: release, pull time, row count and source.
   - **Rerun safe:** if the current release is already saved, it exits without calling the API.
   - **Complete or nothing:** if the rows pulled don't match the count the API reports, nothing is saved.
   - **Crash safe:** it writes to a temporary file and renames it only once the file is fully written.
2. **Load ledger** (`pipeline.py`) rebuilds a `_load_ledger` table in DuckDB from whatever is in `data/raw/`. It verifies each file's row count and release, and fingerprints each file's rows with SHA-256. If two files hold identical rows (for example, after a forced re-pull), only the first is loaded. Tested: a forced re-pull was flagged as a duplicate and skipped.

Coming next: historical releases, then raw, staging and mart SQL models in DuckDB, a trend table with release-over-release change, tests, and a Tableau Public dashboard.

## How to run it

No API key or account is needed. Python 3.10 or later.

```bash
git clone https://github.com/gggrune-labs/er-wait-watch-nyc.git
cd er-wait-watch-nyc
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Build the database from the raw files already in the repo (no network needed)
python pipeline.py

# Optional, needs network: check CMS for a newer release and pull it
python extract/fetch_releases.py
```

The DuckDB file (`data/er_wait_watch.duckdb`) is not committed. `pipeline.py` rebuilds it from the committed raw files on every run.

## Key decisions

See [docs/decisions.md](docs/decisions.md) for each decision and the alternatives I considered, and [docs/api_findings.md](docs/api_findings.md) for what testing the CMS API turned up.

## What I'd explore next

[To be added]

## Where AI helped

[To be added]

## Data source

Centers for Medicare & Medicaid Services, Provider Data Catalog: Timely and Effective Care - Hospital (dataset `yv7e-xc69`). Public data, no API key required.

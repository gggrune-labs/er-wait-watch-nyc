# ER Wait Watch NYC

Tracks how long patients wait in emergency departments at every NYC hospital, release by release, using public CMS data.

> Status: pipeline complete through tested trend mart. Six quarterly releases (measurement windows Oct 2023 to Dec 2025), 33 NYC hospitals. Tableau Public dashboard in progress.

## About me

I'm Greg Grunewald, a data analyst in Brooklyn with about five years in healthcare operations. As Technical Lead on my capstone, I designed and built a HIPAA-compliant, event-driven pipeline on GCP. This project carries the same ideas into a public pipeline anyone can run.

## The problem

CMS publishes median ER wait times (measure OP-18b) for every US hospital, but each quarterly release is a snapshot. To see whether a hospital is getting better or worse, or where it ranks among NYC peers, you have to download and line up several releases by hand.

## Who it's for

Quality analysts at NYC hospitals who report ED throughput to leadership. What they need in one line: how much their median ED time moved since the last release, and where they rank among NYC hospitals.

## What it shows so far

Latest release (measurement window Jan to Dec 2025), 31 NYC hospitals with a reported score:

- **NYC median:** 215 minutes.
- **Range:** 136 minutes (Harlem Hospital Center) to 300 minutes (NewYork-Presbyterian/Queens).
- **Biggest moves since the previous release:** NewYork-Presbyterian/Queens up 20 minutes (280 to 300), now the longest wait in NYC. Mount Sinai Hospital up 16 (248 to 264). St Barnabas Hospital down 22 (301 to 279).

Each release covers a rolling 12-month window that overlaps the previous one by 9 months, so quarter-to-quarter changes are naturally small. A 15-minute move is flagged as a real shift. Scores are not risk-adjusted: hospitals differ in size and in how sick their patients are.

## How it works

1. **Current release** (`extract/fetch_releases.py`) pulls every New York row from the CMS API (*Timely and Effective Care - Hospital*), 500 rows per page, and saves it unchanged to `data/raw/<release_date>/` as timestamped JSON.
   - **Rerun safe:** if the current release is already saved, it exits without calling the API.
   - **Complete or nothing:** if the rows pulled don't match the count the API reports, nothing is saved.
   - **Crash safe:** it writes to a temporary file and renames it only once the file is fully written.
2. **Past releases** (`extract/fetch_archives.py`) come from CMS's quarterly ZIP archives, because the API only serves the current release. The script pulls the NY rows out of each archive's hospital CSV, renames the CSV's display headers (`"Measure ID"`) to the API's field names (`measure_id`), and saves them in the same format as the API pull. The ZIPs are deleted afterward; only the NY rows are kept.
   - **Packaging changes handled:** the 2026-08-13 archive moved the CSV into a folder, added a prefix to its name, and included macOS `__MACOSX` copies. The script matches the file by an exact pattern and stops if it finds zero or several matches.
   - **Header check:** if a release's columns don't match the expected 16, it stops and names what changed. All five archives passed.
   - **Download check:** CMS's server dropped a connection mid-file during testing, so the script verifies each ZIP's size and validity before reading it.
3. **Load ledger** (`pipeline.py`) fingerprints each raw file's rows with SHA-256, checks each file's row count and release, and skips any file whose rows duplicate an earlier one. Tested: a forced re-pull was flagged as a duplicate and skipped.
4. **Raw layer** (`sql/01_raw.sql`) loads every ledger-approved file into one DuckDB table, all as text, with each row tagged by its source file.
5. **Staging layer** (`sql/02_staging.sql`) keeps NYC hospitals (the five boroughs' counties) and the OP-18 measures, converts dates and scores to real types, and records why a score is missing instead of dropping the row.
   - 33 NYC hospitals appear in every release. 2 are specialty hospitals with no reported ED wait time (CMS footnote 5), so comparisons cover 31.
6. **Trend mart** (`sql/03_mart_hospital_trend.sql`) has one row per hospital per release for OP-18b, built with window functions:
   - `LAG()` puts each hospital's previous-release score beside its current one, giving the change in minutes.
   - `RANK()` places each hospital among NYC hospitals in that release (1 = shortest wait).
   - `MEDIAN()` attaches the NYC median for that release to every row.
   - Flags mark changes of 15 minutes or more and scores above the NYC median. Hospitals without a score get NULL rank and flags, not a misleading 0.
7. **Tests** (`tests/test_pipeline.py`) build the whole pipeline from the committed raw files into a fresh in-memory database and check 7 rules: no duplicate hospital per release, scores between 0 and 1,440 minutes, NYC boroughs only, every raw row traces to an approved ledger file, raw rows equal ledger rows, flags agree with the 15-minute threshold (NULL-safe), and a second full run produces an identical mart. I also broke the threshold on purpose to confirm the flags test catches it.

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

# Run the data tests
python -m pytest -v

# Optional, needs network: refresh the raw data
python extract/fetch_releases.py   # current release from the API
python extract/fetch_archives.py   # past releases from the CMS archives
```

The DuckDB file (`data/er_wait_watch.duckdb`) is not committed. `pipeline.py` rebuilds it from the committed raw files on every run.

## Key decisions

See [docs/decisions.md](docs/decisions.md) for each decision and the alternatives I considered, and [docs/api_findings.md](docs/api_findings.md) for what testing the CMS API turned up.

## What I'd explore next

- **Volume and acuity context.** Wait times aren't risk-adjusted. CMS's ED volume measure (EDV) would let analysts compare hospitals of similar size instead of a trauma center against a small community hospital.
- **Behavioral health waits.** Add OP-18c (median ED time for psychiatric and mental health patients) as a second view. It's already in staging.
- **Statewide and national benchmarks.** Pull the Timely and Effective Care State and National datasets so each hospital can be compared with New York and the US, not just NYC.
- **VA hospitals.** NYC's VA medical centers report in a separate CMS dataset (`ptds-r8im`) and are left out of this version.
- **dbt and cloud storage.** Port the SQL layers to dbt models with built-in tests, and move raw storage to S3 with a warehouse such as Snowflake.
- **Full change history (SCD Type 2).** Track hospital name and address changes over time with valid-from and valid-to dates.
- **Automated quarterly refresh.** A scheduled job that checks the catalog's "modified" date and runs the pipeline only when CMS publishes a new release.
- **Incremental loading.** At six releases, a full rebuild takes about a second. Once history grows large, the load ledger is already in place to load only new files.

## Where AI helped

I used Claude as a pair programmer and tutor. It drafted the Python extract scripts, the load ledger and the raw-layer SQL, and explained each piece. I chose the data source, audience and scope; tested the CMS API myself to find its quirks (the page-size limit, the archive packaging change, the column-name differences); ran and debugged every step; and wrote the staging and trend mart SQL myself, with AI reviewing it and catching errors. Every decision in docs/decisions.md is one I made and can explain.

## Data source

Centers for Medicare & Medicaid Services, Provider Data Catalog: Timely and Effective Care - Hospital (dataset `yv7e-xc69`), current release via the API and past releases from the CMS hospital data archives. Public data, no API key required.

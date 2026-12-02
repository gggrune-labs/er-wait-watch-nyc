# ER Wait Watch NYC

Tracks how long patients wait in emergency departments at every NYC hospital, release by release, using public CMS data.

> Status: complete. Six quarterly releases (measurement windows Oct 2023 to Dec 2025), 33 NYC hospitals, 7 passing data tests, and a published Tableau Public dashboard.


## The problem

CMS publishes median ER wait times (measure OP-18b) for every US hospital, but each quarterly release is a snapshot. To see whether a hospital is getting better or worse, or where it ranks among NYC peers, you have to download and line up several releases by hand.

## Who it's for

Quality analysts at NYC hospitals who report ED throughput to leadership. What they need in one line: how much their median ED time moved since the last release, and where they rank among NYC hospitals.

## The dashboard

**[View it on Tableau Public](https://public.tableau.com/views/ERWaitWatchNYC/Dashboard1)**

![ER Wait Watch NYC dashboard](docs/er_wait_watch_nyc_tableau.png)

Pick a hospital to see its median ER wait, change since last quarter, NYC rank (1 = shortest wait) and its trend against the NYC median. Built from `exports/tableau/mart_hospital_trend.csv`, which the pipeline produces.

## What it shows

Latest release (measurement window Jan to Dec 2025), 33 NYC hospitals appear in every release. 2 are specialty hospitals (NY Eye and Ear Infirmary of Mount Sinai and Hospital for Special Surgery) with no reported ED wait time; CMS footnote 5 marks them "Results are not available for this reporting period," so comparisons cover 31.

- **NYC median:** 215 minutes.
- **Range:** 136 minutes (Harlem Hospital Center) to 300 minutes (NewYork-Presbyterian/Queens).
- **Biggest moves since the previous release:** NewYork-Presbyterian/Queens up 20 minutes (280 to 300), now the longest wait in NYC. Mount Sinai Hospital up 16 (248 to 264). St Barnabas Hospital down 22 (301 to 279).
- **Citywide trend:** the NYC median moved from 218 minutes (Oct 2023 to Sep 2024) to 215 minutes (Jan to Dec 2025).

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
4. **Raw layer** (`sql/01_raw.sql`) loads every ledger-approved file into one

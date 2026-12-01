"""
Pipeline runner for ER Wait Watch NYC.

Rebuilds the DuckDB database from the raw JSON files in data/raw/. No network needed.
Every run is a full rebuild, so running it twice on the same raw files gives the same
result (idempotent). The database file itself isn't committed; anyone can rebuild it.

Steps:
    1. Load ledger: fingerprint each raw file, verify it, decide whether to load it.
    2. Raw layer (sql/01_raw.sql): load approved raw files into one table, all text.
    3. Staging layer (sql/02_staging.sql): NYC hospitals, OP-18 measures, typed.

Usage:
    python pipeline.py
"""

import hashlib
import json
import os
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent
RAW_DIR = REPO_ROOT / "data" / "raw"
DB_PATH = REPO_ROOT / "data" / "er_wait_watch.duckdb"
SQL_DIR = REPO_ROOT / "sql"


def fingerprint_rows(rows):
    """SHA-256 of the rows only, in a fixed text form.

    I hash the rows, not the whole file, because each file also stores its pull time.
    Two pulls of identical data would have different file hashes but the same row hash.
    sort_keys=True makes the text form identical no matter what order the keys came in.
    """
    canonical = json.dumps(rows, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def scan_raw_files():
    """Read every raw file, verify it, and decide whether it should be loaded.

    Files are read in name order. Within a release, names start with the pull time,
    so the earliest copy of any data is the one kept, and later identical copies are
    marked as duplicates.
    """
    entries = []
    first_seen = {}  # row hash -> path of the first file that had those rows

    for path in sorted(RAW_DIR.glob("*/*.json")):
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)

        metadata = payload.get("metadata", {})
        rows = payload.get("results", [])
        rel_path = path.relative_to(REPO_ROOT).as_posix()

        # Check 1: the file is complete. The extract wrote the row count into the
        # metadata, so the rows in the file must match it.
        if metadata.get("row_count") != len(rows):
            raise RuntimeError(
                f"{rel_path}: metadata says {metadata.get('row_count')} rows, file has {len(rows)}"
            )

        # Check 2: the file is in the right folder for its release.
        if metadata.get("release_date") != path.parent.name:
            raise RuntimeError(
                f"{rel_path}: metadata release {metadata.get('release_date')} "
                f"doesn't match folder {path.parent.name}"
            )

        row_hash = fingerprint_rows(rows)
        duplicate_of = first_seen.get(row_hash)
        if duplicate_of is None:
            first_seen[row_hash] = rel_path

        entries.append((
            rel_path,
            row_hash,
            metadata["release_date"],
            metadata.get("state"),
            metadata.get("pulled_at_utc", "")[:19],  # keep 'YYYY-MM-DDTHH:MM:SS'
            len(rows),
            duplicate_of is None,                    # should_load
            duplicate_of,
        ))

    return entries


def build_ledger(con):
    """Rebuild the _load_ledger table from what's in data/raw/ right now."""
    entries = scan_raw_files()
    if not entries:
        raise RuntimeError(f"No raw files found in {RAW_DIR}. Run extract/fetch_releases.py first.")

    con.execute("""
        CREATE OR REPLACE TABLE _load_ledger (
            file_path      VARCHAR PRIMARY KEY,
            row_hash       VARCHAR NOT NULL,
            release_date   DATE NOT NULL,
            state          VARCHAR,
            pulled_at_utc  TIMESTAMP,
            row_count      INTEGER NOT NULL,
            should_load    BOOLEAN NOT NULL,
            duplicate_of   VARCHAR
        )
    """)
    con.executemany("INSERT INTO _load_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?)", entries)

    loaded = sum(1 for e in entries if e[6])
    print(f"Ledger: {len(entries)} raw file(s) found, {loaded} to load, {len(entries) - loaded} duplicate(s) skipped")


def run_sql(con, filename):
    """Run one SQL file. Paths inside the SQL are relative to the repo root."""
    path = SQL_DIR / filename
    con.execute(path.read_text())
    print(f"Ran {filename}")


def main():
    os.chdir(REPO_ROOT)  # so 'data/raw/...' in the SQL matches the ledger's file paths
    con = duckdb.connect(str(DB_PATH))
    try:
        build_ledger(con)
        run_sql(con, "01_raw.sql")
        run_sql(con, "02_staging.sql")
        run_sql(con, "03_mart_hospital_trend.sql")
        (REPO_ROOT / "exports" / "tableau").mkdir(parents=True, exist_ok=True)
        run_sql(con, "04_export.sql")
        con.sql("""
            SELECT nyc_rank, hospitals_ranked AS of_n, facility_name, borough,
                   score_minutes, prev_score_minutes, change_minutes,
                   nyc_median_minutes, is_worse_than_last_release AS worse,
                   is_better_than_last_release AS better
            FROM mart_hospital_trend
            WHERE release_date = (SELECT max(release_date) FROM mart_hospital_trend)
            ORDER BY nyc_rank NULLS LAST
        """).show(max_rows=40)
    finally:
        con.close()


if __name__ == "__main__":
    main()

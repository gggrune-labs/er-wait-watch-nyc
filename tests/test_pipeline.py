import os
from pathlib import Path

import duckdb
import pytest

import pipeline

NYC_BOROUGHS = ("MANHATTAN", "BROOKLYN", "QUEENS", "BRONX", "STATEN ISLAND")
MIN_SCORE_MINUTES = 0
MAX_SCORE_MINUTES = 1440      # 24 hours: a median ED stay over a day would mean bad data
CHANGE_THRESHOLD = 15         # must match the threshold in sql/03_mart_hospital_trend.sql
SQL_FILES = ["01_raw.sql", "02_staging.sql", "03_mart_hospital_trend.sql"]


def build_all(con):
    """Run the same steps as pipeline.py, using its own functions."""
    pipeline.build_ledger(con)
    for name in SQL_FILES:
        pipeline.run_sql(con, name)


@pytest.fixture(scope="session")
def db():
    """Build the pipeline once into an in-memory database and share it across tests."""
    previous_cwd = Path.cwd()
    os.chdir(pipeline.REPO_ROOT)  # SQL paths like 'data/raw/...' are relative to the repo
    con = duckdb.connect(":memory:")
    try:
        build_all(con)
        yield con
    finally:
        con.close()
        os.chdir(previous_cwd)


def test_no_duplicate_hospital_per_release(db):
    """Each facility_id should appear at most once per release."""
    duplicates = db.execute("""
        SELECT release_date, facility_id, COUNT(*) AS row_count
        FROM mart_hospital_trend
        GROUP BY release_date, facility_id
        HAVING COUNT(*) > 1
    """).fetchall()
    assert not duplicates, f"Duplicate hospital/release rows: {duplicates[:10]}"


def test_scores_are_within_sane_range(db):
    """Non-NULL scores must be between 0 and 1,440 minutes."""
    invalid_scores = db.execute("""
        SELECT facility_id, facility_name, release_date, score_minutes
        FROM mart_hospital_trend
        WHERE score_minutes IS NOT NULL
          AND (score_minutes < ? OR score_minutes > ?)
    """, [MIN_SCORE_MINUTES, MAX_SCORE_MINUTES]).fetchall()
    assert not invalid_scores, (
        f"Scores outside {MIN_SCORE_MINUTES}-{MAX_SCORE_MINUTES} minutes: {invalid_scores[:10]}"
    )


def test_only_nyc_boroughs_appear(db):
    """Only the five NYC boroughs should appear in the mart."""
    invalid_boroughs = db.execute("""
        SELECT DISTINCT borough
        FROM mart_hospital_trend
        WHERE borough IS NULL
           OR borough NOT IN (?, ?, ?, ?, ?)
    """, list(NYC_BOROUGHS)).fetchall()
    assert not invalid_boroughs, f"Unexpected or NULL borough values: {invalid_boroughs}"


def test_every_raw_row_traces_to_load_ledger(db):
    """Every raw source_file must match an approved file_path in _load_ledger."""
    orphaned_rows = db.execute("""
        SELECT raw.source_file, COUNT(*) AS row_count
        FROM raw_hospital_measures AS raw
        LEFT JOIN _load_ledger AS ledger
          ON ledger.file_path = raw.source_file
         AND ledger.should_load
        WHERE ledger.file_path IS NULL
        GROUP BY raw.source_file
    """).fetchall()
    assert not orphaned_rows, f"Raw rows missing from _load_ledger: {orphaned_rows[:10]}"


def test_raw_row_count_matches_ledger(db):
    """Nothing lost or doubled: raw rows must equal the ledger's approved row count."""
    raw_rows, ledger_rows = db.execute("""
        SELECT
            (SELECT COUNT(*) FROM raw_hospital_measures),
            (SELECT SUM(row_count) FROM _load_ledger WHERE should_load)
    """).fetchone()
    assert raw_rows == ledger_rows, f"Raw has {raw_rows} rows, ledger approved {ledger_rows}"


def test_change_flags_match_change_minutes(db):
    """Change flags must match the +/-15-minute thresholds, including NULLs."""
    mismatches = db.execute("""
        SELECT facility_id, release_date, change_minutes,
               is_worse_than_last_release, is_better_than_last_release
        FROM mart_hospital_trend
        WHERE is_worse_than_last_release  IS DISTINCT FROM (change_minutes >= ?)
           OR is_better_than_last_release IS DISTINCT FROM (change_minutes <= ?)
    """, [CHANGE_THRESHOLD, -CHANGE_THRESHOLD]).fetchall()
    assert not mismatches, (
        f"Change flags disagree with the +/-{CHANGE_THRESHOLD}-minute thresholds: {mismatches[:10]}"
    )


def test_running_pipeline_twice_gives_identical_mart(db):
    """Idempotency: a second full run must produce exactly the same rows, not just the same count."""
    snapshot_sql = "SELECT * FROM mart_hospital_trend ORDER BY release_date, facility_id"
    first_run = db.execute(snapshot_sql).fetchall()

    build_all(db)

    second_run = db.execute(snapshot_sql).fetchall()
    assert first_run == second_run, "Mart contents changed between two runs on the same raw files"

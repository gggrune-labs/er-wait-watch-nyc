"""
Historical extract for ER Wait Watch NYC.

The CMS API only serves the current release. Past releases live in quarterly ZIP
archives on data.cms.gov, one ZIP per release with every hospital dataset bundled.
This script downloads the archives listed below, pulls the New York rows out of the
Timely and Effective Care - Hospital CSV, renames the CSV columns to match the API's
field names, and saves them to data/raw/<archive_date>/ in the same format as
fetch_releases.py. Staging can then treat every release the same way.

The ZIPs are downloaded to a temporary folder and deleted automatically afterward.
Only the filtered NY rows are kept in the repo.

Usage:
    python extract/fetch_archives.py                                # all dates below
    python extract/fetch_archives.py --dates 2025-08-14 2025-11-26  # specific dates
    python extract/fetch_archives.py --force                        # re-pull even if saved
"""

import argparse
import csv
import io
import json
import re
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import PurePosixPath, Path

import requests

# Shared settings and the rerun check come from the API extract, so both
# extracts name, place and skip files the same way.
from fetch_releases import (
    DATASET_ID,
    MAX_RETRIES,
    RAW_DIR,
    REPO_ROOT,
    TIMEOUT_SECONDS,
    already_pulled,
)

ARCHIVE_URL = (
    "https://data.cms.gov/provider-data/sites/default/files/"
    "dataset-archives/theme/hospitals/hospitals_{date}.zip"
)

# CMS changed the archive packaging in 2026:
#   2025 archives:  Timely_and_Effective_Care-Hospital.csv  (top level of the ZIP)
#   2026-08-13:     hospitals_2026-08-13/yv7e-xc69_2026-07-22_Timely_and_Effective_Care-Hospital.csv
# The pattern accepts both. It's anchored at the start so it rejects the Rural Emergency
# Hospital file (..._REH_Timely_and_Effective_Care-Hospital.csv), which ends the same way.
CSV_PATTERN = re.compile(
    rf"^(?:{re.escape(DATASET_ID)}_\d{{4}}-\d{{2}}-\d{{2}}_)?Timely_and_Effective_Care-Hospital\.csv$"
)

# Copied by hand from data.cms.gov/provider-data/archived-data/hospitals.
# CMS names each ZIP by its publish date (e.g. 2025-08-14), so the dates can't be
# generated. Roughly one per quarter. Skipped on purpose:
#   2026-09-30: 3 MB versus about 14 MB for the others, looks like an off-cycle partial update.
#   2026-11-12: appears to be the release the API already serves (pulled as 2026-10-19).
ARCHIVE_DATES = ["2025-08-14", "2025-11-26", "2026-02-25", "2026-05-13", "2026-08-13"]

# The archive CSV uses display headers ("Measure ID"), the API uses field names
# ("measure_id"). Renaming here gives every raw file the same columns.
CSV_TO_API_COLUMNS = {
    "Facility ID": "facility_id",
    "Facility Name": "facility_name",
    "Address": "address",
    "City/Town": "citytown",
    "State": "state",
    "ZIP Code": "zip_code",
    "County/Parish": "countyparish",
    "Telephone Number": "telephone_number",
    "Condition": "_condition",
    "Measure ID": "measure_id",
    "Measure Name": "measure_name",
    "Score": "score",
    "Sample": "sample",
    "Footnote": "footnote",
    "Start Date": "start_date",
    "End Date": "end_date",
}


def download(url, dest):
    """Stream a ZIP to disk in 1 MB chunks, then confirm it arrived whole.

    Two completeness checks, because CMS's server has dropped connections mid-file
    (curl error 18 during testing):
      1. Bytes written must match the size the server reported (Content-Length).
      2. The file must open as a valid ZIP. A cut-off ZIP fails here, because a
         ZIP's table of contents sits at the very end of the file.
    A failed check is retried like a network error. Any 4xx other than 429
    (for example a 404 from a mistyped date) stops at once.
    """
    problem = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            with requests.get(url, stream=True, timeout=TIMEOUT_SECONDS) as response:
                if response.status_code != 200:
                    if response.status_code != 429 and response.status_code < 500:
                        raise RuntimeError(f"HTTP {response.status_code} for {url}")
                    problem = f"HTTP {response.status_code}"
                else:
                    written = 0
                    with open(dest, "wb") as f:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            f.write(chunk)
                            written += len(chunk)

                    # Only compare sizes when the server didn't compress the transfer,
                    # since Content-Length then counts compressed bytes.
                    reported = response.headers.get("Content-Length")
                    compressed = response.headers.get("Content-Encoding")
                    if reported and not compressed and int(reported) != written:
                        problem = f"incomplete download: {written:,} of {int(reported):,} bytes"
                    elif not zipfile.is_zipfile(dest):
                        problem = "downloaded file is not a valid ZIP"
                    else:
                        return
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as err:
            problem = f"network error: {err}"

        if attempt < MAX_RETRIES:
            wait = 2 ** attempt
            print(f"  {problem}. Retrying in {wait}s (attempt {attempt} of {MAX_RETRIES})")
            time.sleep(wait)

    raise RuntimeError(f"Gave up after {MAX_RETRIES} attempts: {problem}")


def find_csv(zf, zip_name):
    """Return the ZIP entry for the hospital CSV, wherever CMS put it.

    Skips macOS __MACOSX/ resource-fork files (hidden 212-byte copies that a Mac adds
    to ZIPs it creates) and matches the file name exactly by CSV_PATTERN. Stops if it
    finds zero or several matches, rather than guessing which file is right.
    """
    matches = [
        name for name in zf.namelist()
        if not name.startswith("__MACOSX/")
        and CSV_PATTERN.match(PurePosixPath(name).name)
    ]
    if len(matches) != 1:
        timely = [n for n in zf.namelist() if "timely" in n.lower() and not n.startswith("__MACOSX/")]
        raise RuntimeError(
            f"{zip_name}: expected exactly 1 hospital CSV, found {len(matches)}. "
            f"Timely files in the ZIP: {timely}"
        )
    return matches[0]


def read_state_rows(zip_path, state):
    """Read the hospital CSV straight out of the ZIP and keep one state's rows.

    The CSV is read row by row without unzipping it to disk. csv.DictReader handles
    quoted values with commas inside them, which plain text splitting would break.
    Every value stays as text, exactly like the API sends it (so a Facility ID like
    010001 keeps its leading zero).
    """
    with zipfile.ZipFile(zip_path) as zf:
        member = find_csv(zf, zip_path.name)

        with zf.open(member) as raw:
            # utf-8-sig quietly drops the invisible marker some exports put at the start
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))

            # Header check: if CMS added, removed or renamed a column in this release,
            # stop and say exactly what changed, instead of saving mislabeled data.
            header = set(reader.fieldnames or [])
            expected = set(CSV_TO_API_COLUMNS)
            if header != expected:
                raise RuntimeError(
                    f"{zip_path.name}: header changed. "
                    f"Missing: {sorted(expected - header)}. New: {sorted(header - expected)}"
                )

            rows = [
                {CSV_TO_API_COLUMNS[name]: value for name, value in record.items()}
                for record in reader
                if record["State"] == state
            ]

    return rows, member


def save(rows, archive_date, state, url, source_file):
    """Write rows in the same envelope as fetch_releases.py, plus where they came from."""
    pulled_at = datetime.now(timezone.utc)
    release_dir = RAW_DIR / archive_date
    release_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{DATASET_ID}_{state}_{pulled_at:%Y%m%dT%H%M%SZ}.json"
    final_path = release_dir / filename
    tmp_path = release_dir / (filename + ".tmp")

    payload = {
        "metadata": {
            "dataset_id": DATASET_ID,
            "release_date": archive_date,
            "state": state,
            "pulled_at_utc": pulled_at.isoformat(timespec="seconds"),
            "row_count": len(rows),
            "source": "archive",
            "source_url": url,
            "source_file": source_file,  # the CSV's real path inside the ZIP
        },
        "results": rows,
    }

    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    tmp_path.rename(final_path)  # the real file only appears once fully written
    return final_path


def summarize(rows):
    """Print what the rows hold, as a quick check for T10 (did measures change?)."""
    op18 = sorted({r["measure_id"] for r in rows if r["measure_id"].startswith("OP_18")})
    op18b = [r for r in rows if r["measure_id"] == "OP_18b"]
    windows = sorted({(r["start_date"], r["end_date"]) for r in op18b})
    print(f"  OP-18 measures present: {', '.join(op18) or 'none'}")
    print(f"  OP_18b: {len(op18b)} NY hospitals, window(s): {windows}")

    pairs = {(r["facility_id"], r["measure_id"]) for r in rows}
    if len(pairs) != len(rows):
        print(f"  WARNING: {len(rows) - len(pairs)} rows repeat a hospital + measure pair")


def pull_archive(archive_date, state, force):
    datetime.strptime(archive_date, "%Y-%m-%d")  # catch a typo before downloading

    if already_pulled(archive_date, state) and not force:
        print(f"{archive_date}: already saved, skipping (use --force to re-pull)")
        return

    url = ARCHIVE_URL.format(date=archive_date)
    print(f"{archive_date}: downloading {url}")

    # The ZIP lives in a temp folder that is deleted when this block ends,
    # so no 15 MB files pile up in Downloads or in the repo.
    with tempfile.TemporaryDirectory() as tmp:
        zip_path = Path(tmp) / f"hospitals_{archive_date}.zip"
        download(url, zip_path)
        rows, member = read_state_rows(zip_path, state)

    if not rows:
        raise RuntimeError(f"{archive_date}: no {state} rows found")

    path = save(rows, archive_date, state, url, member)
    print(f"  Read {member}")
    print(f"  Saved {len(rows)} rows to {path.relative_to(REPO_ROOT)}")
    summarize(rows)


def main():
    parser = argparse.ArgumentParser(description="Pull past CMS releases from the archive ZIPs.")
    parser.add_argument("--dates", nargs="+", default=ARCHIVE_DATES, help="Archive dates (YYYY-MM-DD)")
    parser.add_argument("--state", default="NY", help="Two-letter state code (default: NY)")
    parser.add_argument("--force", action="store_true", help="Re-pull even if already saved")
    args = parser.parse_args()

    for archive_date in args.dates:
        pull_archive(archive_date, args.state.upper(), args.force)


if __name__ == "__main__":
    main()

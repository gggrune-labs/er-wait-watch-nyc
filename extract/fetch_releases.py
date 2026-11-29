"""Pull New York rows from the CMS Timely and Effective Care - Hospital dataset.

Saves one timestamped JSON file per run to data/raw/<release_date>/.
If the current release is already saved, it skips the pull (use --force to pull again).
"""

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

DATASET_ID = "yv7e-xc69"
API_BASE = "https://data.cms.gov/provider-data/api/1"
METADATA_URL = f"{API_BASE}/metastore/schemas/dataset/items/{DATASET_ID}"
QUERY_URL = f"{API_BASE}/datastore/query/{DATASET_ID}/0"

PAGE_SIZE = 500  # tested: 500 works, 2000 returns HTTP 400 (see docs/api_findings.md)
MAX_RETRIES = 3
TIMEOUT_SECONDS = 60

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = REPO_ROOT / "data" / "raw"


def get_json(url, params=None):
    """GET a URL and return its JSON. Retries network errors, 429 and 5xx responses."""
    problem = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = requests.get(url, params=params, timeout=TIMEOUT_SECONDS)
        except (requests.ConnectionError, requests.Timeout) as err:
            problem = f"network error: {err}"
        else:
            if response.status_code == 200:
                return response.json()
            if response.status_code != 429 and response.status_code < 500:
                # Any other 4xx means the request itself is wrong. Retrying won't fix it.
                raise RuntimeError(
                    f"HTTP {response.status_code} from {response.url}\n{response.text[:300]}"
                )
            problem = f"HTTP {response.status_code}"

        if attempt < MAX_RETRIES:
            wait = 2 ** attempt
            print(f"  {problem}. Retrying in {wait}s (attempt {attempt} of {MAX_RETRIES})")
            time.sleep(wait)

    raise RuntimeError(f"Gave up after {MAX_RETRIES} attempts: {problem}")


def get_release_date():
    """Use the dataset's 'modified' date in the CMS catalog as the release ID (YYYY-MM-DD)."""
    metadata = get_json(METADATA_URL)
    modified = metadata.get("modified")
    if not modified:
        raise RuntimeError("Dataset metadata has no 'modified' date")
    release_date = modified[:10]
    datetime.strptime(release_date, "%Y-%m-%d")  # fails loudly if CMS changes the format
    return release_date


def already_pulled(release_date, state):
    """True if a raw file for this release and state is already saved."""
    release_dir = RAW_DIR / release_date
    return any(release_dir.glob(f"{DATASET_ID}_{state}_*.json"))


def query_params(state, offset):
    """Query parameters for one page of rows for one state."""
    return {
        "limit": PAGE_SIZE,
        "offset": offset,
        "count": "true",
        "conditions[0][property]": "state",
        "conditions[0][value]": state,
        "conditions[0][operator]": "=",
        # A fixed sort order keeps pages from overlapping or skipping rows between calls
        "sorts[0][property]": "facility_id",
        "sorts[0][order]": "asc",
        "sorts[1][property]": "measure_id",
        "sorts[1][order]": "asc",
    }


def fetch_rows(state):
    """Page through the API until every row for the state is pulled."""
    rows = []
    offset = 0
    expected = None

    while True:
        page = get_json(QUERY_URL, query_params(state, offset))
        if expected is None:
            expected = int(page.get("count", 0))
            print(f"API reports {expected} rows for {state}")

        results = page.get("results", [])
        rows.extend(results)
        print(f"  offset {offset}: {len(results)} rows ({len(rows)} so far)")

        if len(results) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    return rows, expected


def check_rows(rows, expected):
    """Stop if the pull is incomplete. Warn if hospital + measure pairs repeat."""
    if len(rows) != expected:
        raise RuntimeError(f"Row count mismatch: API reported {expected}, pulled {len(rows)}")

    pairs = {(row.get("facility_id"), row.get("measure_id")) for row in rows}
    if len(pairs) != len(rows):
        print(
            f"  WARNING: {len(rows) - len(pairs)} rows repeat a hospital + measure pair. "
            "Check whether paging overlapped or the data really has repeats."
        )


def save(rows, release_date, state):
    """Write rows plus pull metadata to data/raw/<release_date>/. Writes to a temp file first."""
    pulled_at = datetime.now(timezone.utc)
    release_dir = RAW_DIR / release_date
    release_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{DATASET_ID}_{state}_{pulled_at:%Y%m%dT%H%M%SZ}.json"
    final_path = release_dir / filename
    tmp_path = release_dir / (filename + ".tmp")

    payload = {
        "metadata": {
            "dataset_id": DATASET_ID,
            "release_date": release_date,
            "state": state,
            "pulled_at_utc": pulled_at.isoformat(timespec="seconds"),
            "row_count": len(rows),
            "source_url": QUERY_URL,
        },
        "results": rows,
    }

    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    tmp_path.rename(final_path)  # the real file only appears once it is fully written
    return final_path


def main():
    parser = argparse.ArgumentParser(description="Pull CMS Timely and Effective Care rows for one state.")
    parser.add_argument("--state", default="NY", help="Two-letter state code (default: NY)")
    parser.add_argument("--force", action="store_true", help="Pull again even if this release is saved")
    args = parser.parse_args()
    state = args.state.upper()

    release_date = get_release_date()
    print(f"Current release: {release_date}")

    if already_pulled(release_date, state) and not args.force:
        print(f"Already have {state} rows for release {release_date}. Nothing to do (use --force to pull again).")
        return

    rows, expected = fetch_rows(state)
    check_rows(rows, expected)
    path = save(rows, release_date, state)
    print(f"Saved {len(rows)} rows to {path.relative_to(REPO_ROOT)}")


if __name__ == "__main__":
    main()

-- Raw layer: every row from every raw JSON file the ledger approved, kept as text.
-- One row per hospital, per measure, per release. No cleaning happens here.

CREATE OR REPLACE TABLE raw_hospital_measures AS
WITH files AS (
    SELECT
        filename,
        unnest(results) AS r                      -- one row per item in the "results" list
    FROM read_json('data/raw/*/*.json', filename = true)
)
SELECT
    l.release_date,                               -- from the ledger, already a DATE
    f.filename          AS source_file,           -- every row traces back to its file
    r.facility_id,
    r.facility_name,
    r.address,
    r.citytown,
    r.state,
    r.zip_code,
    r.countyparish,
    r.telephone_number,
    r._condition        AS condition,
    r.measure_id,
    r.measure_name,
    r.score,
    r.sample,
    r.footnote,
    r.start_date,
    r.end_date
FROM files AS f
JOIN _load_ledger AS l
  ON l.file_path = f.filename
 AND l.should_load;

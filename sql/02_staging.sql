CREATE OR REPLACE TABLE stg_ed_wait_times AS
SELECT
    release_date,
    facility_id,
    facility_name,
    countyparish                                AS county,
    CASE countyparish
        WHEN 'NEW YORK' THEN 'MANHATTAN'
        WHEN 'KINGS'    THEN 'BROOKLYN'
        WHEN 'QUEENS'   THEN 'QUEENS'
        WHEN 'BRONX'    THEN 'BRONX'
        WHEN 'RICHMOND' THEN 'STATEN ISLAND'
    END                                         AS borough,
    measure_id,
    measure_name,
    TRY_CAST(score AS INTEGER)                  AS score_minutes,
    CASE WHEN TRY_CAST(score AS INTEGER) IS NULL THEN score END AS score_missing_reason,
    TRY_CAST(sample AS INTEGER)                 AS sample_size,
    NULLIF(footnote, '')                        AS footnote,
    strptime(start_date, '%m/%d/%Y')::DATE      AS period_start,
    strptime(end_date, '%m/%d/%Y')::DATE        AS period_end,
    source_file
FROM raw_hospital_measures
WHERE countyparish IN ('NEW YORK', 'KINGS', 'QUEENS', 'BRONX', 'RICHMOND')
  AND measure_id LIKE 'OP_18%';

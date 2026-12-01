-- Trend mart: OP-18b median ED minutes, one row per NYC hospital per release.
-- Adds change since the previous release, NYC rank and median, and flags.
-- This is the table the dashboard reads.
-- Source: stg_ed_wait_times (created by 02_staging.sql).

CREATE OR REPLACE TABLE mart_hospital_trend AS
WITH op18b AS (
    -- Step 1: keep only the target measure and its core fields.
    SELECT
        release_date,
        period_start,
        period_end,
        facility_id,
        facility_name,
        borough,
        score_minutes,
        score_missing_reason,
        footnote
    FROM stg_ed_wait_times
    WHERE measure_id = 'OP_18b'
),

with_windows AS (
    -- Step 2: calculate release-to-release and NYC-wide comparisons.
    SELECT
        *,
        LAG(score_minutes) OVER (
            PARTITION BY facility_id
            ORDER BY period_end
        ) AS prev_score_minutes,

        CASE
            WHEN score_minutes IS NOT NULL THEN
                RANK() OVER (
                    PARTITION BY release_date
                    ORDER BY score_minutes ASC
                )
        END AS nyc_rank,

        COUNT(score_minutes) OVER (
            PARTITION BY release_date
        ) AS hospitals_ranked,

        MEDIAN(score_minutes) OVER (
            PARTITION BY release_date
        ) AS nyc_median_minutes
    FROM op18b
)

-- Step 3: calculate changes and comparison flags.
SELECT
    *,
    score_minutes - prev_score_minutes AS change_minutes,

    (score_minutes - prev_score_minutes) >= 15
        AS is_worse_than_last_release,

    (score_minutes - prev_score_minutes) <= -15
        AS is_better_than_last_release,

    score_minutes > nyc_median_minutes
        AS is_above_nyc_median
FROM with_windows;

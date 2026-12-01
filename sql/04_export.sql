COPY (
    SELECT *
    FROM mart_hospital_trend
    ORDER BY release_date, facility_id
) TO 'exports/tableau/mart_hospital_trend.csv' (HEADER, DELIMITER ',');

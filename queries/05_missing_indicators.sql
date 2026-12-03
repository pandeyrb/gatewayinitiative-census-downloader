-- Find the most frequently missing estimates among stored block-group records.
-- Change level_id = 5 to 4 (tract) or 3 (city).
SELECT
    i.acs_code,
    i.indicator_name,
    i.table_code,
    COUNT(*) AS total_observations,
    COUNT(*) FILTER (WHERE o.value IS NULL) AS missing_values,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE o.value IS NULL)
        / NULLIF(COUNT(*), 0), 2
    ) AS missing_percentage
FROM acs.observations AS o
JOIN acs.indicators AS i ON o.acs_code = i.acs_code
JOIN geo.areas AS a ON o.area_id = a.area_id
WHERE a.level_id = 5
  AND o.year = 2022
GROUP BY i.acs_code, i.indicator_name, i.table_code
ORDER BY missing_percentage DESC, i.acs_code;

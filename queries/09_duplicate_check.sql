-- Check for duplicate observations by indicator, area, and year.
-- Expected result: zero rows, because of the unique constraint.
SELECT
    acs_code,
    area_id,
    year,
    COUNT(*) AS duplicate_count
FROM acs.observations
GROUP BY acs_code, area_id, year
HAVING COUNT(*) > 1
ORDER BY duplicate_count DESC;

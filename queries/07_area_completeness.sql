-- Count distinct stored indicators for each city, tract, and block group.
-- Lower counts can be expected at finer levels; this is a diagnostic, not proof of an error.
SELECT
    a.area_id,
    a.area_name,
    l.level_name,
    COUNT(DISTINCT o.acs_code) AS indicators_present
FROM geo.areas AS a
JOIN geo.levels AS l ON a.level_id = l.level_id
LEFT JOIN acs.observations AS o
    ON a.area_id = o.area_id
   AND o.year = 2022
WHERE a.level_id IN (3, 4, 5)
GROUP BY a.area_id, a.area_name, l.level_name
ORDER BY indicators_present ASC, a.area_name;

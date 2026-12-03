-- Count geographic areas registered at each level.
SELECT
    l.level_name,
    COUNT(*) AS total_areas
FROM geo.areas AS a
JOIN geo.levels AS l ON a.level_id = l.level_id
GROUP BY l.level_name
ORDER BY total_areas DESC;

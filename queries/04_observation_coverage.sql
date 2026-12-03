-- Count stored, available, and missing estimates by geography level and category.
SELECT
    l.level_name,
    c.category_name,
    COUNT(*) AS total_observations,
    COUNT(o.value) AS available_observations,
    COUNT(*) - COUNT(o.value) AS missing_observations
FROM acs.observations AS o
JOIN geo.areas AS a ON o.area_id = a.area_id
JOIN geo.levels AS l ON a.level_id = l.level_id
JOIN acs.indicators AS i ON o.acs_code = i.acs_code
JOIN acs.categories AS c ON i.category_id = c.category_id
WHERE o.year = 2022
GROUP BY l.level_name, c.category_name
ORDER BY l.level_name, c.category_name;

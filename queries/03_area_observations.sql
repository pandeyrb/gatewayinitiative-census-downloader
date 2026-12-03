-- All 2022 observations for Lawrence (area_id = 3).
-- Change area_id and year to inspect another geography or vintage.
SELECT
    a.area_name,
    c.category_name,
    i.indicator_name,
    o.acs_code,
    o.value,
    o.error,
    o.year
FROM acs.observations AS o
JOIN geo.areas AS a ON o.area_id = a.area_id
JOIN acs.indicators AS i ON o.acs_code = i.acs_code
JOIN acs.categories AS c ON i.category_id = c.category_id
WHERE a.area_id = 3
  AND o.year = 2022
ORDER BY c.category_name, i.indicator_name;

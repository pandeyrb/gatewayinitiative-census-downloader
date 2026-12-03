-- Compare city-level 2022 total population across all loaded cities.
-- B01001_001E = total population.
SELECT
    a.area_name AS city,
    a.geoid,
    i.indicator_name,
    o.value,
    o.error,
    o.year
FROM acs.observations AS o
JOIN geo.areas AS a ON o.area_id = a.area_id
JOIN acs.indicators AS i ON o.acs_code = i.acs_code
WHERE a.level_id = 3
  AND o.acs_code = 'B01001_001E'
  AND o.year = 2022
ORDER BY o.value DESC NULLS LAST;

-- Compare 2022 total population across Lawrence's directly linked tracts.
-- B01001_001E = total population; Lawrence area_id = 3.
SELECT
    a.area_name,
    a.geoid,
    o.value,
    o.error,
    o.year
FROM acs.observations AS o
JOIN geo.areas AS a ON o.area_id = a.area_id
WHERE a.level_id = 4
  AND a.parent_id = 3
  AND o.acs_code = 'B01001_001E'
  AND o.year = 2022
ORDER BY o.value DESC NULLS LAST;

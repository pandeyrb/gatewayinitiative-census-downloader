-- View each geographic area and its parent.
SELECT
    a.area_id,
    a.area_name,
    l.level_name,
    a.geoid,
    p.area_name AS parent_area,
    a.is_gateway_city
FROM geo.areas AS a
JOIN geo.levels AS l ON a.level_id = l.level_id
LEFT JOIN geo.areas AS p ON a.parent_id = p.area_id
ORDER BY a.area_id;

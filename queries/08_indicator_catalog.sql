-- List cataloged indicators in the Education category.
-- Try Demographics, Economics, Housing, or Health instead.
SELECT
    c.category_name,
    i.acs_code,
    i.table_code,
    i.indicator_name
FROM acs.indicators AS i
JOIN acs.categories AS c ON i.category_id = c.category_id
WHERE c.category_name = 'Education'
ORDER BY i.table_code, i.acs_code;

# Database repository guidance

- The project uses PostgreSQL. The root .env supplies DB_HOST, DB_PORT, DB_NAME, DB_USER, and DB_PASSWORD to database/connection.py. Keep credential values out of commits and command output.
- database/transform.py prepares downloaded census data for loading. database/load.py writes to geo.areas, acs.indicators, and acs.observations.
- scripts/import_to_postgres.py loads census data. scripts/import_indicators.py loads the indicator catalog from outputs/codebooks/ and corrects labels already stored, so regenerate the codebooks (main.py --codebook) after changing a label in config/topics/. tests/test_import_indicators.py checks this on a throwaway local PostgreSQL server.
- scripts/import_boundaries.py matches Massachusetts shapefile features to geo.areas by geography level and GEOID, then writes to geo.boundaries. The inputs are under shapefiles/.
- queries/README.md describes the read-only SQL library for the geo and acs schemas. Start with 01_geographic_hierarchy.sql for parent relationships, 02_geography_counts.sql for geography counts, and 03_area_observations.sql for ACS values. Check year and area filters before interpreting results.
- Use scripts/test_connection.py to check connectivity. The import scripts write to the configured database, so confirm the target before running them.

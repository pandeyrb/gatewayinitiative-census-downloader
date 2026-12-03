# Gateway Initiative — PostgreSQL Query Library

Ten reusable SQL queries for the current `geo` and `acs` schemas.

**How to use:** Place this `queries/` folder at the root of `gatewayinitiative-census-downloader/`. Open any `.sql` file in pgAdmin Query Tool (or VS Code with a PostgreSQL connection) and run it against your GWI database.

**Customize:** Several queries use `2022`, `area_id = 3` (Lawrence), `level_id = 5` (Block Group), or a sample ACS code. Read the comments at the top of each SQL file before adapting.

**Notes:** Missing data is reported with SQL `NULL`; queries count existing records, not omitted geography/indicator combinations. Tracts currently use the project's simplified city-parent association; this does not certify geographic containment.

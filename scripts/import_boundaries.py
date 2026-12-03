import geopandas as gpd
from database.connection import get_connection
from shapely.geometry import MultiPolygon
import pandas as pd
from sqlalchemy import text
from psycopg.rows import dict_row


def extract_boundaries(file_path):
    # Read shapefile using GeoPandas
    gdf = gpd.read_file(file_path)

    # Inspect column names
    print(gdf.columns)

    # Confirm GEOID column exists
    if 'GEOID' not in gdf.columns:
        raise ValueError("GEOID column is missing from the shapefile")
    
    # Confirm source CRS exists
    if gdf.crs is None:
        raise ValueError("Source CRS is missing from the shapefile")
    
    # Return GeoDataFrame
    return gdf


def get_area_lookup(connection, level_id):
    # Query geo.areas
    query = "SELECT area_id, geoid FROM geo.areas WHERE level_id = %s"

    # Retrieve area_id and geoid for requested level
    with connection.cursor() as cursor:
        cursor.execute(query, (level_id,))
        area_lookup = cursor.fetchall()
        
    # Preserve GEOID as a string
    area_lookup = [(area_id, str(geoid)) for area_id, geoid in area_lookup]

    # Return lookup dataframe
    return area_lookup


def transform_boundaries(gdf, area_lookup, year):

    # Select GEOID and geometry columns
    gdf = gdf[['GEOID', 'geometry']].copy()

    # Rename GEOID to geoid
    gdf = gdf.rename(columns={'GEOID': 'geoid'})

    # Standardize GEOID data types
    gdf['geoid'] = gdf['geoid'].astype(str)

    area_lookup = pd.DataFrame(
        area_lookup, columns=['area_id', 'geoid']
    ).copy()

    area_lookup['geoid'] = area_lookup['geoid'].astype(str)

    # Reproject to EPSG:4326
    gdf = gdf.to_crs(epsg=4326)

    # Report missing target geographic areas
    missing = area_lookup[
        ~area_lookup['geoid'].isin(gdf['geoid'])
    ]

    if not missing.empty:
        print("Missing geographic boundaries:")
        print(missing)

    # Match geographic areas using GEOID
    gdf = gdf.merge(
        area_lookup,
        on='geoid',
        how='left',
        validate='one_to_one'
    )

    # Filter to geographic areas in database
    gdf = gdf.dropna(subset=['area_id']).copy()
    gdf['area_id'] = gdf['area_id'].astype('int64')

    # Check that matching boundaries exist
    if gdf.empty:
        raise ValueError("No matching geographic boundaries found.")

    # Check for invalid, missing or empty geometries
    invalid = gdf[
        ~gdf.geometry.is_valid |
        gdf.geometry.is_empty |
        gdf.geometry.isna()
    ]

    if not invalid.empty:
        print(invalid[['area_id', 'geoid']])
        raise ValueError("Invalid or empty geometries detected.")

    # Convert Polygon to MultiPolygon
    gdf['geometry'] = gdf.geometry.apply(
        lambda geom: MultiPolygon([geom])
        if geom.geom_type == 'Polygon'
        else geom
    )

    # Verify geometry types
    if not gdf.geom_type.eq('MultiPolygon').all():
        raise ValueError("Unexpected geometry type detected.")

    # Add boundary_year
    gdf['boundary_year'] = year

    # Rename geometry column to geom
    gdf = gdf.rename_geometry('geom')

    # Select final columns
    gdf = gdf[['area_id', 'boundary_year', 'geom']]

    # Print transformation summary
    print(f"Transformed {len(gdf)} geographic boundaries.")
    print(f"Missing boundaries: {len(missing)}")
    print(f"CRS: {gdf.crs}")
    print(gdf.geom_type.value_counts())

    # Return transformed GeoDataFrame
    return gdf


def load_boundaries(gdf, connection):

    # Convert geometries to database-compatible format
    records = [
        {
            'area_id': int(row.area_id),
            'boundary_year': int(row.boundary_year),
            'geom': row.geom.wkt
        }
        for row in gdf.itertuples(index=False)
    ]

    # Define insert and conflict-handling query
    query = """
        INSERT INTO geo.boundaries (
            area_id,
            boundary_year,
            geom
        )
        VALUES (
            %(area_id)s,
            %(boundary_year)s,
            ST_GeomFromText(%(geom)s, 4326)
        )
        ON CONFLICT (area_id, boundary_year)
        DO UPDATE SET
            geom = EXCLUDED.geom;
    """

    if not records:
        print("No boundaries to load.")
        return

    # Execute database transaction
    try:
        with connection.cursor() as cursor:
            cursor.executemany(query, records)

        connection.commit()

    except Exception:
        connection.rollback()
        raise

    print(f"Successfully processed {len(records)} boundaries.")


from psycopg.rows import dict_row
import pandas as pd


def validate_boundaries(connection, year):

    # Count loaded boundaries and check spatial integrity
    query = """
        SELECT
            COUNT(*) AS total_boundaries,

            COUNT(DISTINCT area_id) AS unique_areas,

            COUNT(*) FILTER (
                WHERE NOT ST_IsValid(geom)
            ) AS invalid_geometries,

            COUNT(*) FILTER (
                WHERE ST_IsEmpty(geom)
            ) AS empty_geometries,

            COUNT(*) FILTER (
                WHERE geom IS NULL
            ) AS missing_geometries,

            COUNT(*) FILTER (
                WHERE ST_SRID(geom) != 4326
            ) AS incorrect_srid,

            COUNT(*) FILTER (
                WHERE ST_GeometryType(geom) != 'ST_MultiPolygon'
            ) AS incorrect_geometry_type

        FROM geo.boundaries
        WHERE boundary_year = %(year)s;
    """

    # Check geographic coverage by level
    coverage_query = """
        SELECT
            l.level_name,
            COUNT(a.area_id) AS expected_boundaries,
            COUNT(b.boundary_id) AS loaded_boundaries,
            COUNT(a.area_id) - COUNT(b.boundary_id)
                AS missing_boundaries

        FROM geo.areas a

        JOIN geo.levels l
            ON a.level_id = l.level_id

        LEFT JOIN geo.boundaries b
            ON a.area_id = b.area_id
            AND b.boundary_year = %(year)s

        GROUP BY l.level_id, l.level_name
        ORDER BY l.level_id;
    """

    # Identify missing geographic boundaries
    missing_query = """
        SELECT
            a.area_id,
            a.area_name,
            a.geoid,
            l.level_name

        FROM geo.areas a

        JOIN geo.levels l
            ON a.level_id = l.level_id

        LEFT JOIN geo.boundaries b
            ON a.area_id = b.area_id
            AND b.boundary_year = %(year)s

        WHERE b.boundary_id IS NULL

        ORDER BY a.level_id, a.geoid;
    """

    # Execute validation queries
    with connection.cursor(row_factory=dict_row) as cursor:

        cursor.execute(query, {'year': year})
        results = cursor.fetchone()

        cursor.execute(coverage_query, {'year': year})
        coverage = cursor.fetchall()

        cursor.execute(missing_query, {'year': year})
        missing = cursor.fetchall()

    # Print spatial validation summary
    print(f"\nBoundary Validation — {year}")
    print("-" * 50)

    for key, value in results.items():
        print(f"{key}: {value}")

    # Print geographic coverage
    print("\nGeographic Coverage:")
    print(pd.DataFrame(coverage).to_string(index=False))

    # Report missing boundaries
    if missing:
        print("\nMissing Boundaries:")
        print(pd.DataFrame(missing).to_string(index=False))

    # Determine spatial validation status
    spatial_passed = (
        results['total_boundaries'] > 0
        and results['total_boundaries'] == results['unique_areas']
        and results['invalid_geometries'] == 0
        and results['empty_geometries'] == 0
        and results['missing_geometries'] == 0
        and results['incorrect_srid'] == 0
        and results['incorrect_geometry_type'] == 0
    )

    # Print validation status
    print("\nValidation Status:")

    print(
        f"Spatial integrity: "
        f"{'PASSED' if spatial_passed else 'FAILED'}"
    )

    print(
        f"Geographic coverage: "
        f"{'PASSED' if not missing else 'INCOMPLETE'}"
    )

    return {
        'spatial_passed': spatial_passed,
        'coverage_passed': not missing,
        'statistics': dict(results),
        'coverage': pd.DataFrame(coverage),
        'missing_boundaries': pd.DataFrame(missing)
    }


def main():

    print("Starting geographic ETL pipeline...")

    # Define import parameters
    year = 2022
    level_id = 4  # Verify census tract level_id

    file_path = (
        "C:\\Users\\walzm\\Documents\\projects\\gatewayinitiative-census-downloader\\shapefiles\\MA Census Tracts"
    )

    # Establish database connection
    connection = get_connection()

    try:

        # Extract geographic boundaries
        print("\nExtracting boundaries...")
        gdf = extract_boundaries(file_path)

        # Retrieve geographic lookup
        print("\nRetrieving geographic lookup...")
        area_lookup = get_area_lookup(connection, level_id)

        # Transform geographic boundaries
        print("\nTransforming boundaries...")
        transformed = transform_boundaries(
            gdf,
            area_lookup,
            year
        )

        # Load boundaries into PostgreSQL
        print("\nLoading boundaries...")
        load_boundaries(transformed, connection)

        # Validate loaded boundaries
        print("\nValidating boundaries...")
        results = validate_boundaries(connection, year)

        if results['spatial_passed']:
            print("\nSpatial validation passed.")
        else:
            raise RuntimeError("Spatial validation failed.")

        if not results['coverage_passed']:
            print("Warning: Geographic coverage is incomplete.")

        print("\nGeographic ETL pipeline completed.")

    except Exception as e:

        connection.rollback()
        print(f"\nPipeline failed: {e}")
        raise

    finally:

        connection.close()
        print("Database connection closed.")


if __name__ == "__main__":
    main()
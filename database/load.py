import pandas as pd
from database.connection import get_connection

def load_observations(df):
    sql_insert = """
    INSERT INTO acs.observations (acs_code, area_id, value, error, year)
    VALUES (%s, %s, %s, %s, %s)
    ON CONFLICT (acs_code, area_id, year) DO UPDATE SET value = EXCLUDED.value, error = EXCLUDED.error;
    """

    #Important: Convert DataFrame rows into Python tuples for psycopg
    records = []
    for row in df.itertuples(index=False):
        records.append((
            str(row.acs_code), 
            str(row.area_id),
            None if pd.isna(row.value) else float(row.value), 
            None if pd.isna(row.error) else float(row.error),
            int(row.year)
            ))

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql_insert, records)

    print(f"Inserted/Updated {len(records)} records into acs.observations.")


def load_indicators(df):
    # Prepare SQL INSERT statement
    sql_insert = '''
    INSERT INTO acs.indicators (acs_code, category_id, indicator_name, table_code)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (acs_code) DO NOTHING'''

    # Convert DataFrame rows into tuples
    records = []
    for row in df.itertuples(index=False):
        records.append((
            str(row.acs_code),
            int(row.category_id),
            str(row.indicator_name),
            str(row.table_code)
        ))
    # Connect to PostgreSQL and Execute INSERT statements
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql_insert, records)

    # Report results
    print(f"Processed {len(records)} indicator records.")


 
def load_geographies(df):
    # Prepare SQL INSERT statement
    sql_insert = '''
        INSERT INTO geo.areas (
            area_name,
            level_id,
            parent_id,
            geoid,
            is_gateway_city
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (level_id, geoid) DO NOTHING;
    '''

    # Convert DataFrame rows into tuples
    records = []

    for row in df.itertuples(index=False):
        records.append((
            str(row.area_name),
            int(row.level_id),
            None if pd.isna(row.parent_id) else int(row.parent_id),
            str(row.geoid),
            bool(row.is_gateway_city)
        ))

    # Connect to PostgreSQL and execute INSERT statements
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(sql_insert, records)

    # Report results
    print(f"Processed {len(records)} geographic area records.")



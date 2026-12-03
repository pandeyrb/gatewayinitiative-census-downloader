import pandas as pd
from pathlib import Path
from database.connection import get_connection
from database.transform import transform_acs
from database.load import load_observations


def main():
    print("Starting ETL pipeline...")

    with get_connection() as conn:
        print("Connected to PostgreSQL!")

        with conn.cursor() as cur:
            cur.execute("""
                SELECT area_id, geoid
                FROM geo.areas
                WHERE geoid IS NOT NULL;
            """)

            area_lookup = pd.DataFrame(
                cur.fetchall(),
                columns=["area_id", "geoid"]
            )

    print("Geographic lookup:")
    print(area_lookup)

    # Find all Lawrence 2022 place-level csv files
    data_dir = Path("outputs")
    years_dirs = sorted(p for p in data_dir.glob("*lawrence/*/2022") if p.is_dir())

    # Validation that we found the expected directories
    if not years_dirs:
        raise FileNotFoundError("No 2022 directories found.")


     # Step 3: Iterate through each category and geography
    geo_files = ["place.csv", "tract.csv", "block_group.csv"]

    for year_dir in years_dirs:
        for filename in geo_files:

            file = year_dir / filename

            if not file.exists():
                print(f"Skipping missing file: {file}")
                continue

            print(f"\nProcessing {file}...")

            year = int(file.parent.name)

            # Step 4: Transform observations
            df = transform_acs(
                file_path=file,
                year=year,
                area_lookup=area_lookup
            )

            print("Transformed observations:")
            print(df.head())
            print("Total observations:", len(df))

            # Load into PostgreSQL
            load_observations(df)

    print('ACS import complete.')

if __name__ == "__main__":
    main()
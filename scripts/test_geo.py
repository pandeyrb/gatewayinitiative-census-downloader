from database.transform import transform_geographies
from database.load import load_geographies
import pandas as pd
from database.connection import get_connection

def main():

    # Step 1: Retrieve existing census tracts from PostgreSQL
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT geoid, area_id
                FROM geo.areas
                WHERE level_id = 4
                  AND geoid IS NOT NULL;
            """)

            tract_df = pd.DataFrame(
                cur.fetchall(),
                columns=["geoid", "area_id"]
            )

    # Step 2: Create tract GEOID -> area_id lookup
    tract_df["geoid"] = tract_df["geoid"].astype(str)
    tract_lookup = tract_df.set_index("geoid")["area_id"]

    print("Tract lookup:")
    print(tract_df.head())

    # Step 3: Transform Lawrence's block groups
    df_bg = transform_geographies(
        file_path="outputs/lawrence/demographics/2022/block_group.csv",
        level_id=5,
        city_area_id=3,
        tract_lookup=tract_lookup
    )

    # Step 4: Validate transformation
    print("\nTransformed block groups:")
    print(df_bg.head())

    print("\nTotal block groups:", len(df_bg))
    print("Missing parent IDs:", df_bg["parent_id"].isna().sum())
    print("Duplicate GEOIDs:", df_bg["geoid"].duplicated().sum())

    print("\nGEOID lengths:")
    print(df_bg["geoid"].str.len().value_counts())

    # Step 5: Load into PostgreSQL
    # Leave commented until validation passes
    load_geographies(df_bg)


if __name__ == "__main__":
    main()


from pathlib import Path
from database.connection import get_connection
from database.transform import transform_indicators
from database.load import load_indicators

def main():
    print("Starting indicator import...")

    # Establish path to codebooks and find all matching files
    codebook_dir = Path("outputs/codebooks")
    codebook_list = sorted(codebook_dir.glob("*_codebook.csv"))

    # Retrieve category names and IDs from PostgreSQL
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT category_name, category_id
                FROM acs.categories;
            """)

            category_lookup = {
                name.lower(): category_id
                for name, category_id in cur.fetchall()
            }

    # Loop through all codebooks
    for codebook in codebook_list:

        # Extract category name from filename
        category_name = codebook.stem.removesuffix("_codebook").lower()

        #Handle differences between codebook filenames and db category names
        category_aliases = {'economic': 'economics'}

        category_name = category_aliases.get(category_name, category_name)

        # Match category name to its PostgreSQL ID
        category_id = category_lookup.get(category_name)

        if category_id is None:
            raise ValueError(
                f"Category '{category_name}' not found in PostgreSQL"
            )

        # Transform codebook into indicator records
        df = transform_indicators(
            file_path=codebook,
            category_id=category_id
        )

        print(f"Transformed {len(df)} indicators from {codebook.name}.")

        # Load indicators into PostgreSQL
        load_indicators(df)

    print("Indicator import finished!")


if __name__ == "__main__":
    main()

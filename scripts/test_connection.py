from database.connection import get_connection

def main():
    print("Attempting to connect to PostgreSQL...")

    with get_connection() as conn:
        print("Successfully connected to PostgreSQL!")

        with conn.cursor() as cur:
            cur.execute("SELECT current_database();")
            print("Database:", cur.fetchone()[0])

            cur.execute("SELECT * FROM geo.areas;")
            rows = cur.fetchall()

            print(f"Found {len(rows)} geographic areas.")

            for row in rows:
                print(row)

if __name__ == "__main__":
    main()
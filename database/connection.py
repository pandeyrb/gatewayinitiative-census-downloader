import os
import psycopg
from dotenv import load_dotenv

# access environment variables from .env file
load_dotenv()

# The function get_connection() allows us to access the varaibles in the .env file and connect to the PostgreSQL database. It returns a connection object that can be used to interact with the database.
# All of this is information about GWI that is stored in .env
def get_connection():
    return psycopg.connect(
        host=os.getenv("DB_HOST"),
        port=os.getenv("DB_PORT"),
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD")
    )
"""Re-importing indicators must correct labels that are already stored, and change nothing else.

Starts a throwaway PostgreSQL server in a temp folder, so PostgreSQL must be installed (initdb and pg_ctl).
The database in .env is never touched.
Run from the repo root:  python tests/test_import_indicators.py
"""
import contextlib
import csv
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# The columns that load_indicators and import_indicators use; the repo has no schema file to load instead.
SCHEMA = """
CREATE SCHEMA acs;
CREATE TABLE acs.categories (category_id int PRIMARY KEY, category_name text NOT NULL UNIQUE);
CREATE TABLE acs.indicators (
    acs_code text PRIMARY KEY,
    category_id int NOT NULL REFERENCES acs.categories,
    indicator_name varchar(255) NOT NULL,
    table_code text NOT NULL
);
INSERT INTO acs.categories VALUES (1, 'Commuting'), (2, 'Demographics'), (3, 'Employment');
"""


def pg_tool(name):
    found = shutil.which(name)
    if not found and shutil.which("pg_config"):
        bindir = subprocess.check_output(["pg_config", "--bindir"], text=True).strip()
        found = shutil.which(name, path=bindir)
    if not found:
        raise RuntimeError(f"{name} not found: install PostgreSQL and put its bin folder on PATH")
    return found


def setUpModule():
    global import_indicators, get_connection, server_dir
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    # Set before database.connection is imported: values from .env never replace ones already set.
    os.environ.update(DB_HOST="127.0.0.1", DB_PORT=str(port), DB_NAME="postgres", DB_USER="test", DB_PASSWORD="")
    from database.connection import get_connection
    from scripts import import_indicators

    server_dir = Path(tempfile.mkdtemp())
    data = server_dir / "data"
    options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
    try:
        subprocess.run([pg_tool("initdb"), "-D", str(data), "-U", "test", "-A", "trust", "-E", "UTF8"],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run([pg_tool("pg_ctl"), "-D", str(data), "-o", options, "-l", str(server_dir / "log"), "-w", "start"],
                       check=True, stdout=subprocess.DEVNULL)
        with get_connection() as conn:
            connected_to = conn.execute("SHOW data_directory").fetchone()[0]
        if not os.path.samefile(connected_to, data):
            raise RuntimeError("connected to a database other than the throwaway one; stopping")
    except BaseException:
        tearDownModule()  # not called by the test runner when setup fails
        raise


def tearDownModule():
    if (server_dir / "data" / "postmaster.pid").exists():
        subprocess.run([pg_tool("pg_ctl"), "-D", str(server_dir / "data"), "-m", "immediate", "-w", "stop"],
                       check=True, stdout=subprocess.DEVNULL)
    shutil.rmtree(server_dir, ignore_errors=True)


class ImportIndicatorsTest(unittest.TestCase):
    def setUp(self):
        with get_connection() as conn:
            conn.execute("DROP SCHEMA IF EXISTS acs CASCADE")
            conn.execute(SCHEMA)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder)
        self.codebooks = Path("outputs/codebooks")
        self.codebooks.mkdir(parents=True)

    def run_import(self, **topics):
        """Write one codebook per topic, run the real import, and return what it printed."""
        for topic, labels in topics.items():
            with (self.codebooks / f"{topic}_codebook.csv").open("w", newline="", encoding="utf-8") as fh:
                writer = csv.writer(fh)
                writer.writerow(["variable_code", "label"])
                writer.writerows(labels.items())
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            import_indicators.main()
        return printed.getvalue()

    def stored(self):
        with get_connection() as conn:
            return {code: rest for code, *rest in conn.execute(
                "SELECT acs_code, category_name, indicator_name, table_code "
                "FROM acs.indicators JOIN acs.categories USING (category_id)")}

    def test_reimport_corrects_a_stored_label(self):
        self.run_import(demographics={"B06007_004E": "old label", "B01001_001E": "Total population"})
        fixed = {"B06007_004E": "new label", "B01001_001E": "Total population", "B01001_002E": "Male"}
        printed = self.run_import(demographics=fixed)
        self.assertEqual(self.stored(), {
            "B06007_004E": ["Demographics", "new label", "B06007"],
            "B01001_001E": ["Demographics", "Total population", "B01001"],
            "B01001_002E": ["Demographics", "Male", "B01001"],
        })
        self.assertIn("2 added or relabeled", printed)
        self.assertIn("0 added or relabeled", self.run_import(demographics=fixed))

    def test_code_in_two_topics_follows_the_first_one_imported(self):
        self.run_import(commuting={"B08301_002E": "Car: Total"}, employment={"B08301_002E": "Car"})
        self.assertEqual(self.stored(), {"B08301_002E": ["Commuting", "Car: Total", "B08301"]})
        self.run_import(commuting={"B08301_002E": "Car, truck, or van: Total"})
        self.assertEqual(self.stored(), {"B08301_002E": ["Commuting", "Car, truck, or van: Total", "B08301"]})

    def test_topic_added_later_does_not_take_over_a_code(self):
        self.run_import(employment={"B08301_002E": "Car"})
        self.run_import(commuting={"B08301_002E": "Car: Total"}, employment={"B08301_002E": "Car, truck, or van"})
        self.assertEqual(self.stored(), {"B08301_002E": ["Employment", "Car, truck, or van", "B08301"]})


if __name__ == "__main__":
    unittest.main()

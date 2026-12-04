"""Table shells must hold only estimate codes: the Census lists NAME ("Geographic Area Name") in every
group, and it used to slip into --create-topic YAMLs (it ends in "E").

Offline: the HTTP calls are replaced with a fake group response.
Run from the repo root:  python tests/test_table_shell.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downloader import table_browser, variable_validator  # noqa: E402

GROUP = {"variables": {
    "NAME": {"label": "Geographic Area Name"},
    "GEO_ID": {"label": "Geography"},
    "B16004_001E": {"label": "Estimate!!Total:"},
    "B16004_001EA": {"label": "Annotation of Estimate!!Total:"},
    "B16004_001M": {"label": "Margin of Error!!Total:"},
    "B16004_002E": {"label": "Estimate!!Total:!!5 to 17 years:"},
}}
WANT = {"B16004_001E": "Estimate!!Total:", "B16004_002E": "Estimate!!Total:!!5 to 17 years:"}


def test_table_browser_shell_skips_name():
    real = table_browser._get
    table_browser._get = lambda url: GROUP
    try:
        assert table_browser.fetch_table_shell("B16004", 2022, "acs/acs5") == WANT
    finally:
        table_browser._get = real


def test_validator_shell_skips_name():
    class Resp:
        status_code = 200
        def json(self):
            return GROUP
    real = variable_validator.requests.get
    variable_validator.requests.get = lambda url, timeout: Resp()
    try:
        got = variable_validator._fetch_shell_cached("B16004", 2022, "acs/acs5", Path(tempfile.mkdtemp()))
        assert got == WANT
    finally:
        variable_validator.requests.get = real


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

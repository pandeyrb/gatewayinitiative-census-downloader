"""A run that downloads nothing (or only part) must exit non-zero, not look like success.

Offline: CensusClient.fetch and the label validator are replaced with fakes.
Run from the repo root:  python tests/test_pipeline_failures.py
"""
import sys
import tempfile
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downloader import pipeline  # noqa: E402

LEVELS = ["place", "tract"]


def run(fail_levels):
    out = Path(tempfile.mkdtemp())

    def fake_fetch(self, variables, city_config, level, dry_run=False):
        if level in fail_levels:
            return None
        return pd.DataFrame({"GEOID": ["1"], "geo_level": [level], "NAME": ["x"], variables[0]: [5]})

    pipeline.CensusClient.fetch = fake_fetch
    pipeline.validate_topic = lambda *a, **k: []
    try:
        pipeline.run_pipeline("lawrence", "demographics", 2022, LEVELS, out, ROOT / "config")
        code = None
    except SystemExit as e:
        code = e.code
    files = sorted(p.name for p in (out / "lawrence" / "demographics" / "2022").glob("*.csv"))
    return code, files, (out / "codebooks" / "demographics_codebook.csv").exists()


def test_all_levels_fail_exits_with_error_and_writes_nothing():
    code, files, codebook = run({"place", "tract"})
    assert code and "no data was downloaded" in code, code
    assert files == [] and not codebook


def test_partial_failure_keeps_good_files_but_exits_with_error():
    code, files, codebook = run({"tract"})
    assert code and "download failed for tract" in code, code
    assert files == ["place.csv"] and codebook


def test_success_exits_normally():
    code, files, codebook = run(set())
    assert code is None, code
    assert files == ["all_geo_levels.csv", "place.csv", "tract.csv"] and codebook


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

"""The API must run without the pipeline extra (docling, sentence-transformers, torch).

The deployed API installs only the base dependencies, so importing its entry
point must not pull in any of the pipeline's heavy packages. This runs in a
fresh interpreter because the test session itself may already have imported
them through other tests.
"""

import subprocess
import sys
from pathlib import Path

PIPELINE_ONLY_PACKAGES = ("docling", "sentence_transformers", "torch", "transformers")

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_api_entry_point_does_not_import_pipeline_packages():
    script = (
        "import sys, api.__main__; "
        f"print(','.join(p for p in {PIPELINE_ONLY_PACKAGES!r} if p in sys.modules))"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == ""

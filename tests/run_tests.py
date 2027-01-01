# /// script
# requires-python = ">=3.11"
# dependencies = ["chess", "flask", "numpy", "requests", "python-dotenv", "pytest", "playwright"]
# ///
"""Run all the tests, or some of them.

All of them:  uv run tests/run_tests.py
One file:     uv run tests/run_tests.py -k test_stats
First time:   uv run --with playwright playwright install chromium-headless-shell

Other arguments are passed on to pytest too. The tests need this script because
pytest doesn't read the dependencies above.
"""

import sys
from pathlib import Path

import pytest

if __name__ == "__main__":
    folder = str(Path(__file__).resolve().parent)
    sys.exit(pytest.main([folder, "-q", "-p", "no:cacheprovider", *sys.argv[1:]]))

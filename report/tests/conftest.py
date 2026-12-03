"""Make report/make_figures.py importable as `make_figures` (it is a script, not a package)."""

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _close_figures():
    yield
    plt.close("all")

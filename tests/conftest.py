import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("QL_DATA_DIR", str(tmp_path / "data"))
    from qlaunch.db import DB
    d = DB()
    yield d
    d.close()

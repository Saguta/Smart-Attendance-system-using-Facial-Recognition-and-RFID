import shutil
from pathlib import Path

import pytest

from app import config

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def sample_landing(data_dir):
    for name in ("students", "classes", "enrollments", "sessions", "scans"):
        folder = data_dir / "landing" / name
        folder.mkdir(parents=True)
        shutil.copy(ROOT / "sample_data" / f"{name}.jsonl", folder)
    return data_dir

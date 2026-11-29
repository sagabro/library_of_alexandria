import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from library import config  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Tests never touch the real library, corpus or models."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "DATA", tmp_path / "data")
    for name, relative in [("RAW", "data/raw"), ("DATASETS", "data/datasets"), ("BACKUPS", "data/backups"),
                           ("MODELS", "models"), ("CORPUS_DB", "data/corpus.db"),
                           ("CRAWL_DB", "data/crawl.db"), ("DOCUMENTS_DB", "data/documents.db")]:
        monkeypatch.setattr(config, name, tmp_path / relative)
    monkeypatch.setattr(config, "require_free_space", lambda gigabytes: None)
    monkeypatch.delenv(config.CONTACT_VARIABLE, raising=False)
    return tmp_path

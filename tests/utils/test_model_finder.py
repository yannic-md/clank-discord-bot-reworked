import importlib
from pathlib import Path

import pytest

from core.db.base import Base
from utils.model_finder import import_all_models


def test_every_model_file_is_imported_by_its_dotted_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for relative in ("core/db/models/a/first.py", "core/db/models/b/c/second.py", "core/db/models/top.py"):
        file = tmp_path / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    imported: list[str] = []
    monkeypatch.setattr(importlib, "import_module", imported.append)

    import_all_models()

    assert imported == ["core.db.models.a.first", "core.db.models.b.c.second", "core.db.models.top"]


def test_nothing_is_imported_without_a_models_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    imported: list[str] = []
    monkeypatch.setattr(importlib, "import_module", imported.append)

    import_all_models()

    assert imported == []


def test_the_real_models_register_their_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[2])

    import_all_models()

    assert "builder_interactive_items" in Base.metadata.tables

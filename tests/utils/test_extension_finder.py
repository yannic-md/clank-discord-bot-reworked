from pathlib import Path

import pytest

from utils import extension_finder

# noinspection PyProtectedMember
from utils.extension_finder import _has_setup_function, discover_extensions


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("async def setup(client):\n    pass\n", True),
        ("def setup(client):\n    pass\n", True),
        ("def teardown(client):\n    pass\n", False),
        ("class Cog:\n    def setup(self):\n        pass\n", False),  # a method is no entry point
        ("def outer():\n    def setup():\n        pass\n", False),  # neither is a nested function
        ("setup = None\n", False),
        ("", False),
    ],
)
def test_only_a_top_level_setup_function_makes_a_file_an_extension(tmp_path: Path, source: str, expected: bool) -> None:
    assert _has_setup_function(_write(tmp_path / "module.py", source)) is expected


def test_a_file_that_cannot_be_read_is_no_extension(tmp_path: Path) -> None:
    broken_syntax = _write(tmp_path / "broken.py", "def setup(:\n")
    not_text = tmp_path / "binary.py"
    not_text.write_bytes(b"\xff\xfe\x00\x80 def setup(): pass")

    assert _has_setup_function(broken_syntax) is False
    assert _has_setup_function(not_text) is False


def test_the_files_are_only_looked_at_never_run(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    source = f"open({str(marker)!r}, 'w').close()\nasync def setup(client):\n    pass\n"

    assert _has_setup_function(_write(tmp_path / "side_effect.py", source)) is True
    assert not marker.exists()


def test_every_file_with_a_setup_function_is_found_as_an_import_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "features"
    _write(root / "gift" / "commands.py", "async def setup(client): ...\n")
    _write(root / "misc" / "builder" / "listeners.py", "async def setup(client): ...\n")
    _write(root / "misc" / "helpers.py", "def helper(): ...\n")  # no setup: not an extension
    _write(root / "misc" / "broken.py", "def setup(:\n")
    monkeypatch.setattr(extension_finder, "PACKAGE_EXTENSION_DIR", root)

    assert discover_extensions() == ["features.gift.commands", "features.misc.builder.listeners"]


def test_nothing_is_found_where_there_is_no_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extension_finder, "PACKAGE_EXTENSION_DIR", tmp_path / "missing")

    assert discover_extensions() == []


def test_the_real_project_offers_the_cogs_of_the_interactive_builder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[2])

    found = discover_extensions()

    assert "features.misc.builder.interactive.listeners" in found
    assert found == sorted(found)

from datetime import datetime
from typing import Any

import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.formatting import format_date
from features.misc.builder.library.core import service
from features.misc.builder.library.core.capacity import Capacity, capacities, capacity_text
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import TemplateCatalog, TemplateScope
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import LANGUAGE, view_text
from tests.library.test_library_models_and_filters import PERSONAL, SERVER, entry
from tests.library.test_library_screen import _session, _view
from tests.library_support import FakeLibraryDb


def _catalog(personal: int, server: int) -> TemplateCatalog:
    entries = [entry(number, scope=PERSONAL) for number in range(personal)]
    entries += [entry(1000 + number, scope=SERVER) for number in range(server)]
    return TemplateCatalog(1, 2, entries, [])


def _limits(monkeypatch: pytest.MonkeyPatch, *, personal: int, server: int) -> None:
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", personal)
    monkeypatch.setattr(service, "MAX_TEMPLATES_SERVER", server)


def _says(key: str, **variables: Any) -> str:
    return lt(LANGUAGE, f"screen.capacity.{key}", **variables)


def _lines(*texts: str) -> str:
    """The texts one below the other the way the screen sets them - whatever line breaks the texts have themselves."""
    return "\n".join(texts)


async def _screen_text() -> str:
    """The text of the screen of somebody who has chosen no template."""
    session = _session()
    await load_catalog(session)
    return view_text(await _view(session))


# ------------------------------------------------------------------ the numbers


def test_the_places_of_the_user_and_of_the_server_are_counted_from_their_templates(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=10, server=5)

    assert capacities(_catalog(3, 2)) == [
        Capacity(TemplateScope.PERSONAL, 3, 10),
        Capacity(TemplateScope.SERVER, 2, 5),
    ]


@pytest.mark.parametrize(
    ("used", "running_out", "full"),
    [(0, False, False), (79, False, False), (80, True, False), (99, True, False), (100, False, True), (101, False, True)],
)
def test_the_warning_starts_at_80_percent_and_another_one_takes_over_when_all_places_are_used(
    used: int, running_out: bool, full: bool
) -> None:
    place = Capacity(TemplateScope.PERSONAL, used, 100)

    assert (place.is_running_out, place.is_full) == (running_out, full)


def test_a_limit_that_is_not_a_hundred_is_measured_the_same_way() -> None:
    assert not Capacity(TemplateScope.SERVER, 3, 5).is_running_out  # 60 %
    assert Capacity(TemplateScope.SERVER, 4, 5).is_running_out  # 80 %
    assert Capacity(TemplateScope.SERVER, 0, 0).is_full  # no place at all


# ------------------------------------------------------------------ what is said


def test_the_text_says_how_many_places_are_used_and_how_many_there_are(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=100, server=50)

    text = capacity_text(LANGUAGE, _catalog(12, 3))

    assert text == "\n".join([_says("personal", used=12, limit=100), _says("server", used=3, limit=50)])
    assert all(f"`{number}`" in text for number in (12, 100, 3, 50))


def test_places_that_run_low_get_a_warning_right_below_their_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=10, server=10)

    text = capacity_text(LANGUAGE, _catalog(8, 2))

    assert text == _lines(
        _says("personal", used=8, limit=10),
        _says("almost.personal", used=8, limit=10),
        _says("server", used=2, limit=10),
    )


def test_places_that_are_all_used_get_another_warning_right_below_their_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=10, server=10)

    text = capacity_text(LANGUAGE, _catalog(10, 9))

    assert text == _lines(
        _says("personal", used=10, limit=10),
        _says("full.personal"),
        _says("server", used=9, limit=10),
        _says("almost.server", used=9, limit=10),
    )


def test_each_warning_stays_with_the_numbers_it_is_about_when_both_owners_have_one(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=10, server=10)

    almost = capacity_text(LANGUAGE, _catalog(8, 9))
    full = capacity_text(LANGUAGE, _catalog(10, 10))

    assert almost == _lines(
        _says("personal", used=8, limit=10),
        _says("almost.personal", used=8, limit=10),
        _says("server", used=9, limit=10),
        _says("almost.server", used=9, limit=10),
    )
    assert full == _lines(
        _says("personal", used=10, limit=10),
        _says("full.personal"),
        _says("server", used=10, limit=10),
        _says("full.server"),
    )


def test_the_server_can_be_full_while_the_user_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=10, server=2)

    assert capacity_text(LANGUAGE, _catalog(1, 2)) == _lines(
        _says("personal", used=1, limit=10),
        _says("server", used=2, limit=2),
        _says("full.server"),
    )


def test_there_are_no_warnings_while_there_is_plenty_of_room(monkeypatch: pytest.MonkeyPatch) -> None:
    _limits(monkeypatch, personal=100, server=100)

    assert capacity_text(LANGUAGE, _catalog(5, 5)) == _lines(
        _says("personal", used=5, limit=100), _says("server", used=5, limit=100)
    )


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_text_is_complete_in_every_language(language: SupportedLanguage) -> None:
    for scope in ("personal", "server"):
        for key in (scope, f"almost.{scope}", f"full.{scope}"):
            text = lt(language, f"screen.capacity.{key}", used=8, limit=10)
            assert "{" not in text and "screen.capacity" not in text


# ------------------------------------------------------------------ on the screen


async def test_the_screen_shows_the_places_below_the_line_about_creating_a_template(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limits(monkeypatch, personal=100, server=100)
    library_db.add_embed("Mine")
    library_db.add_server_embed("Ours")
    library_db.add_server_embed("Ours too")

    text = await _screen_text()

    numbers = "\n".join([_says("personal", used=1, limit=100), _says("server", used=2, limit=100)])
    assert numbers in text
    assert text.index(lt(LANGUAGE, "screen.description")) < text.index(numbers)


async def test_the_screen_warns_once_the_places_run_low_and_when_they_are_gone(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limits(monkeypatch, personal=5, server=100)
    for name in ("One", "Two", "Three", "Four"):
        library_db.add_embed(name)
    assert _says("almost.personal", used=4, limit=5) in await _screen_text()

    library_db.add_embed("Five")
    text = await _screen_text()
    assert _says("full.personal") in text and _says("almost.personal", used=5, limit=5) not in text


async def test_a_chosen_template_shows_its_details_and_not_the_places(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = _session()
    catalog = await load_catalog(session)
    session.picker.selected = catalog.entries[0].key

    text = view_text(await _view(session))

    assert _says("personal", used=1, limit=service.limit_for(PERSONAL)) not in text
    assert lt(LANGUAGE, "screen.description") not in text


# ------------------------------------------------------------------ dates


def test_a_day_is_written_the_way_the_language_does() -> None:
    moment = datetime(2026, 12, 3, 23, 59)

    assert format_date(SupportedLanguage.GERMAN, moment) == "03.12.2026"
    assert format_date(SupportedLanguage.ENGLISH, moment) == "2026-12-03"

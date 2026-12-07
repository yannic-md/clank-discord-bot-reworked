from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle
from discord.ui import Button

from core.discord_api.limits import MAX_IMPORT_BYTES
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.library.core.messages import IMPORT_SIZE_TEXT, error_text, lt
from features.misc.builder.library.core.models import LibraryError
from features.misc.builder.library.ui import screen as screen_module
from features.misc.builder.library.ui.dialogs import overwrite as overwrite_module
from features.misc.builder.library.ui.dialogs.overwrite import OverwriteView, question_controls
from features.misc.builder.library.ui.screen import LibraryView, Presenter, presenter
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import LANGUAGE, find_button, view_text
from tests.library.test_library_screen import _session
from tests.library_support import FakeLibraryDb, fake_interaction
from tests.shared_support import (
    erroring_into_the_handler,
    expiring_after_the_message_is_gone,
    expiring_with_a_message,
    expiring_without_a_message,
)


def _text(key: str, **variables: Any) -> str:
    return lt(LANGUAGE, key, **variables)


def _shown(interaction: MagicMock) -> LibraryView | OverwriteView:
    return interaction.response.edit_message.await_args.kwargs["view"]


# ------------------------------------------------------------------ the question


async def test_the_question_names_the_template_and_says_that_it_cannot_be_undone() -> None:
    view = OverwriteView(LANGUAGE, "Rules", on_confirm=AsyncMock(), on_cancel=AsyncMock())

    text = view_text(view)

    assert _text("overwrite.title") in text and _text("overwrite.ask", name="Rules") in text


def test_the_answers_are_to_replace_in_red_or_to_leave_it_in_grey() -> None:
    confirm, cancel = (control.item for control in question_controls(LANGUAGE, AsyncMock(), AsyncMock()))

    assert isinstance(confirm, Button)
    assert isinstance(cancel, Button)
    assert (confirm.label, confirm.style) == (_text("overwrite.confirm"), ButtonStyle.red)
    assert (cancel.label, cancel.style) == (_text("overwrite.cancel"), ButtonStyle.gray)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_question_is_there_in_every_language(language: SupportedLanguage) -> None:
    for key in ("title", "ask", "confirm", "cancel"):
        text = lt(language, f"overwrite.{key}", name="Rules")
        assert text and "{" not in text and "overwrite." not in text


async def test_the_question_ends_when_nobody_answers_and_forwards_what_goes_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    view = OverwriteView(LANGUAGE, "Rules", on_confirm=AsyncMock(), on_cancel=AsyncMock())
    controls = [child for child in view.walk_children() if isinstance(child, Button)]

    await expiring_without_a_message(view)
    await expiring_with_a_message(view, controls)
    await expiring_after_the_message_is_gone(view)
    await erroring_into_the_handler(view, monkeypatch, overwrite_module)


# ------------------------------------------------------------------ asking on the template screen


@pytest.mark.usefixtures("library_db")
async def test_the_question_takes_the_place_of_the_screen_and_the_screen_it_replaces_stops() -> None:
    session = _session()
    before = MagicMock()
    session.active_view = before
    interaction = fake_interaction()

    await presenter(session, edit=True).ask(interaction, "Rules", AsyncMock())

    question = _shown(interaction)
    assert session.active_view is question
    before.stop.assert_called_once_with()
    assert isinstance(question, OverwriteView)
    assert question.message is await interaction.original_response()  # it can end on its own


@pytest.mark.usefixtures("library_db")
async def test_where_the_screen_was_a_message_of_its_own_the_question_is_one_too() -> None:
    session = _session()
    interaction = fake_interaction()

    await Presenter(session, edit=False).ask(interaction, "Rules", AsyncMock())

    view = interaction.response.send_message.await_args.kwargs["view"]
    assert isinstance(view, OverwriteView)
    assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
    interaction.response.edit_message.assert_not_awaited()
    assert session.active_view is view


@pytest.mark.usefixtures("library_db")
async def test_to_replace_goes_on_with_the_screen_following_the_answer() -> None:
    session = _session()
    interaction = fake_interaction()
    replace = AsyncMock()
    await presenter(session, edit=False).ask(interaction, "Rules", replace)

    answer = fake_interaction()
    await find_button(interaction.response.send_message.await_args.kwargs["view"], _text("overwrite.confirm")).callback(
        answer
    )

    (answered, after), _ = replace.await_args_list[-1]
    assert answered is answer
    assert isinstance(after, Presenter)
    assert after.edit is True  # the question is the message to edit from now on


async def test_to_leave_it_shows_the_screen_as_it_was(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    session = _session()
    await load_catalog(session)
    interaction = fake_interaction()
    replace = AsyncMock()
    await presenter(session, edit=True).ask(interaction, "Rules", replace)
    question = _shown(interaction)

    answer = fake_interaction()
    await find_button(question, _text("overwrite.cancel")).callback(answer)

    replace.assert_not_awaited()
    screen = _shown(answer)
    assert isinstance(screen, LibraryView)
    assert session.active_view is screen
    assert _text("screen.title") in view_text(screen) and question.is_finished()  # the question is over


@pytest.mark.usefixtures("library_db")
async def test_the_screen_module_hands_out_the_presenter() -> None:
    assert isinstance(screen_module.presenter(_session(), edit=True), Presenter)


# ------------------------------------------------------------------ the size of a file


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_refusal_of_a_file_that_is_too_large_says_how_large_it_may_be(language: SupportedLanguage) -> None:
    assert f"{MAX_IMPORT_BYTES // 1024} KiB" == IMPORT_SIZE_TEXT
    assert IMPORT_SIZE_TEXT in error_text(language, LibraryError.IMPORT_TOO_LARGE)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_help_of_the_import_window_does_not_name_the_size(language: SupportedLanguage) -> None:
    assert IMPORT_SIZE_TEXT not in translate(language, "builder.library.modals.import.help")

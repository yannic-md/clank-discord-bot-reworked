import logging
from datetime import UTC, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, HTTPException, NotFound

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import when_text
from features.global_chat.channel.closure_confirm import OverwriteView, overwrite_text
from features.global_chat.config import CLOSURE_CONFIRM_TIMEOUT_SECONDS
from tests.global_chat.runtime_support import NOW

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
NEW = NOW + timedelta(hours=2)


#
#                                       THE QUESTION
#


def test_the_new_reason_and_the_new_time_are_part_of_the_sentence() -> None:
    text = overwrite_text(GERMAN, until=NEW, reason="Maintenance")

    assert text == (
        "› `⚠️` - **Sperre überschreiben?** Der Global-Chat ist bereits gesperrt. Soll die bestehende Sperre wirklich mit "
        f"der neuen Begründung `Maintenance` und der neuen Dauer bis {when_text(NEW)} überschrieben werden?"
    )
    assert "\n" not in text  # (one sentence: nothing is added below it)
    assert "Möchtest du" not in text


def test_only_the_reason_is_in_the_sentence_when_it_is_all_that_was_given() -> None:
    text = overwrite_text(ENGLISH, until=None, reason="Maintenance")

    assert text == (
        "› `⚠️` - **Overwrite the lock?** The Global-Chat is locked already. Do you really want to overwrite the existing "
        "lock with the new reason `Maintenance`?"
    )


def test_only_the_time_is_in_the_sentence_when_it_is_all_that_was_given() -> None:
    text = overwrite_text(GERMAN, until=NEW, reason=None)

    assert text.endswith(f"wirklich mit der neuen Dauer bis {when_text(NEW)} überschrieben werden?")
    assert "Begründung" not in text


def test_both_in_english_too() -> None:
    text = overwrite_text(ENGLISH, until=NEW, reason="Maintenance")

    assert text.endswith(f"with the new reason `Maintenance` and the new duration until {when_text(NEW)}?")


def test_what_an_admin_typed_cannot_end_the_code_it_is_shown_in() -> None:
    assert "`a'b`" in overwrite_text(GERMAN, until=None, reason="a`b")


#
#                                       THE BUTTONS
#


def _view(overwrite: AsyncMock | None = None, language: SupportedLanguage = GERMAN) -> tuple[OverwriteView, Any, AsyncMock]:
    interaction = MagicMock()
    interaction.edit_original_response = AsyncMock()
    answer = overwrite or AsyncMock(return_value="Done")
    return OverwriteView(interaction, language, answer), interaction, answer


def _press() -> MagicMock:
    press = MagicMock()
    press.response.defer = AsyncMock()
    press.response.edit_message = AsyncMock()
    press.edit_original_response = AsyncMock()
    return press


@pytest.mark.parametrize(
    ("language", "labels"), [(GERMAN, ("Überschreiben", "Abbrechen")), (ENGLISH, ("Overwrite", "Cancel"))]
)
async def test_there_are_two_buttons_in_the_language_of_the_admin(
    language: SupportedLanguage, labels: tuple[str, str]
) -> None:
    view, _, _ = _view(language=language)

    assert [button.label for button in view.children] == list(labels)  # type: ignore[attr-defined]
    assert [button.style for button in view.children] == [ButtonStyle.danger, ButtonStyle.secondary]  # type: ignore[attr-defined]
    assert view.timeout == CLOSURE_CONFIRM_TIMEOUT_SECONDS


async def test_overwriting_does_what_was_asked_for_and_shows_the_answer_in_place_of_the_question() -> None:
    view, _, answer = _view()
    press = _press()

    await view.children[0].callback(press)

    answer.assert_awaited_once_with()
    press.response.defer.assert_awaited_once()
    press.edit_original_response.assert_awaited_once_with(content="Done", view=None)
    assert view.is_finished()


async def test_cancelling_changes_nothing_and_says_so() -> None:
    view, _, answer = _view()
    press = _press()

    await view.children[1].callback(press)

    answer.assert_not_awaited()
    press.response.edit_message.assert_awaited_once_with(
        content=translate(GERMAN, "global_chat.setup.closure.confirm.cancelled"), view=None
    )
    assert view.is_finished()


async def test_a_button_pressed_twice_or_after_the_other_one_does_nothing_more() -> None:
    view, _, answer = _view()

    await view.children[0].callback(_press())
    again, after_that = _press(), _press()
    await view.children[0].callback(again)
    await view.children[1].callback(after_that)

    answer.assert_awaited_once_with()
    again.response.defer.assert_awaited_once()
    after_that.response.defer.assert_awaited_once()
    after_that.response.edit_message.assert_not_awaited()

    cancelled, _, answer2 = _view()
    await cancelled.children[1].callback(_press())
    late = _press()
    await cancelled.children[0].callback(late)

    answer2.assert_not_awaited()  # (cancelled: it cannot be overwritten any more)
    late.response.defer.assert_awaited_once()


async def test_when_nobody_answers_the_buttons_go_away() -> None:
    view, interaction, _ = _view()

    await view.on_timeout()

    interaction.edit_original_response.assert_awaited_once_with(view=None)


async def test_the_buttons_that_were_used_are_not_touched_when_the_time_runs_out() -> None:
    view, interaction, _ = _view()
    await view.children[0].callback(_press())

    await view.on_timeout()

    interaction.edit_original_response.assert_not_awaited()


@pytest.mark.parametrize("error", [NotFound, HTTPException])
async def test_a_question_that_is_gone_is_no_problem(error: type[HTTPException], caplog: pytest.LogCaptureFixture) -> None:
    view, interaction, _ = _view()
    interaction.edit_original_response.side_effect = error(SimpleNamespace(status=404, reason="x"), "gone")

    with caplog.at_level(logging.INFO, logger="discord"):
        await view.on_timeout()

    assert "Could not take the buttons from the question" in caplog.text


def test_the_time_is_ahead_of_now_in_these_tests() -> None:
    assert NEW.replace(tzinfo=UTC) > NOW.replace(tzinfo=UTC)

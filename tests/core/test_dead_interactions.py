import logging
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Client, HTTPException, Intents, Interaction, InteractionType, SelectOption
from discord.ui import Button, LayoutView, Select, View

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from core.setup import dead_interactions

# noinspection PyProtectedMember
from core.setup.dead_interactions import (
    _disable_and_notify,
    _has_live_handler,
    _is_components_v2,
    _replace_message,
    _view_store_contents,
    _warn_about_missing_view_store,
    handle_dead_interaction,
)

COMPONENT, BUTTON = 2, 2


def _interaction(
    *,
    custom_id: str | None = "embed:x",
    component_type: int | None = BUTTON,
    message_id: int | None = 100,
    v2: bool = False,
    kind: InteractionType = InteractionType.component,
) -> MagicMock:
    interaction: Any = MagicMock(spec=Interaction)
    interaction.id = 7
    interaction.type = kind
    data: dict[str, object] = {}
    if custom_id is not None:
        data["custom_id"] = custom_id
    if component_type is not None:
        data["component_type"] = component_type
    interaction.data = data
    interaction.message = SimpleNamespace(id=message_id, flags=SimpleNamespace(components_v2=v2)) if message_id else None
    interaction.client = MagicMock()
    interaction.response = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _view_store(
    monkeypatch: pytest.MonkeyPatch, views: dict[object, dict[object, object]], dynamic: list[re.Pattern[str]]
) -> None:
    monkeypatch.setattr(dead_interactions, "_view_store_contents", lambda client: (views, dynamic))


def _gone(status: int = 404) -> HTTPException:
    return HTTPException(SimpleNamespace(status=status, reason="reason"), "gone")


# ------------------------------------------------------------------ is anything there to handle the click


def test_the_view_store_of_the_installed_discord_py_can_be_inspected() -> None:
    client = Client(intents=Intents.none())

    views, dynamic_items = _view_store_contents(client)

    assert isinstance(views, dict) and hasattr(dynamic_items, "__iter__")


def test_a_click_without_a_custom_id_or_component_type_is_not_ours_to_judge() -> None:
    assert _has_live_handler(_interaction(custom_id=None)) is True
    assert _has_live_handler(_interaction(component_type=None)) is True


def test_a_discord_py_that_keeps_its_view_store_elsewhere_is_reported_once_and_trusted(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _warn_about_missing_view_store.cache_clear()

    def moved(_client: object) -> tuple[dict[object, object], list[object]]:
        raise AttributeError("_view_store")

    monkeypatch.setattr(dead_interactions, "_view_store_contents", moved)

    with caplog.at_level(logging.ERROR, logger="discord"):
        assert _has_live_handler(_interaction()) is True
        assert _has_live_handler(_interaction()) is True

    assert caplog.text.count("Could not inspect discord.py's view store") == 1


def test_an_item_whose_pattern_matches_handles_the_click_whatever_the_message(monkeypatch: pytest.MonkeyPatch) -> None:
    _view_store(monkeypatch, {}, [re.compile(r"ibtn:[0-9]+")])

    assert _has_live_handler(_interaction(custom_id="ibtn:12")) is True
    assert _has_live_handler(_interaction(custom_id="ibtn:12x")) is False  # the whole id has to match


def test_the_view_of_the_very_message_handles_the_click(monkeypatch: pytest.MonkeyPatch) -> None:
    _view_store(monkeypatch, {100: {(BUTTON, "embed:x"): object()}}, [])

    assert _has_live_handler(_interaction(message_id=100)) is True
    assert _has_live_handler(_interaction(message_id=101)) is False  # another message of the same id of component


def test_a_view_that_belongs_to_no_message_handles_the_click_for_any_message(monkeypatch: pytest.MonkeyPatch) -> None:
    _view_store(monkeypatch, {None: {(BUTTON, "embed:x"): object()}}, [])

    assert _has_live_handler(_interaction(message_id=100)) is True
    assert _has_live_handler(_interaction(message_id=None)) is True


def test_a_click_nobody_will_handle_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _view_store(monkeypatch, {100: {(BUTTON, "another"): object()}}, [])

    assert _has_live_handler(_interaction(message_id=100)) is False
    assert _has_live_handler(_interaction(message_id=None)) is False


def test_a_message_of_components_v2_is_told_by_its_flag() -> None:
    assert _is_components_v2(SimpleNamespace(flags=SimpleNamespace(components_v2=True))) is True  # type: ignore[arg-type]
    assert _is_components_v2(SimpleNamespace(flags=SimpleNamespace(components_v2=False))) is False  # type: ignore[arg-type]


# ------------------------------------------------------------------ answering the click


async def test_a_dead_message_is_replaced_by_the_error_without_its_view() -> None:
    interaction = _interaction()

    await _replace_message(interaction, "gone")

    interaction.response.edit_message.assert_awaited_once_with(content="gone", embeds=[], view=None)


async def test_a_reply_that_cannot_be_delivered_is_only_logged(caplog: pytest.LogCaptureFixture) -> None:
    interaction = _interaction()
    interaction.response.edit_message.side_effect = _gone()

    with caplog.at_level(logging.WARNING, logger="discord"):
        await _replace_message(interaction, "gone")

    assert "Could not deliver dead-interaction reply for interaction 7" in caplog.text


class _FakeView:
    """The view rebuilt from a message: its children, and whether it was stopped."""

    def __init__(self, *children: object) -> None:
        self.children = list(children)
        self.stopped = False

    def walk_children(self) -> list[object]:
        return self.children

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def rebuilt(monkeypatch: pytest.MonkeyPatch) -> dict[str, _FakeView]:
    """What `View.from_message` and `LayoutView.from_message` rebuild: a button, a dropdown and something else."""
    views = {
        "classic": _FakeView(Button(label="a"), Select(options=[SelectOption(label="b")]), SimpleNamespace(disabled=False)),
        "layout": _FakeView(Button(label="c"), SimpleNamespace(disabled=False)),
    }
    monkeypatch.setattr(View, "from_message", classmethod(lambda cls, message, timeout=None: views["classic"]))
    monkeypatch.setattr(LayoutView, "from_message", classmethod(lambda cls, message, timeout=None: views["layout"]))
    return views


async def test_a_classic_message_keeps_its_content_and_has_its_components_disabled(rebuilt: dict[str, _FakeView]) -> None:
    interaction = _interaction(v2=False)

    await _disable_and_notify(interaction, "gone")

    view = rebuilt["classic"]
    assert [child.disabled for child in view.children[:2]] == [True, True]  # type: ignore[attr-defined]
    assert view.children[2].disabled is False  # type: ignore[attr-defined]  # what is no button or dropdown is left alone
    assert view.stopped
    interaction.response.edit_message.assert_awaited_once_with(view=view)
    interaction.followup.send.assert_awaited_once_with("gone", ephemeral=True)


async def test_a_message_of_components_v2_is_rebuilt_as_a_layout_view(rebuilt: dict[str, _FakeView]) -> None:
    interaction = _interaction(v2=True)

    await _disable_and_notify(interaction, "gone")

    assert rebuilt["layout"].children[0].disabled is True  # type: ignore[attr-defined]
    interaction.response.edit_message.assert_awaited_once_with(view=rebuilt["layout"])


async def test_without_a_message_the_error_replaces_what_is_there(rebuilt: dict[str, _FakeView]) -> None:
    interaction = _interaction(message_id=None)

    await _disable_and_notify(interaction, "gone")

    interaction.response.edit_message.assert_awaited_once_with(content="gone", embeds=[], view=None)


async def test_a_message_that_cannot_be_disabled_is_only_logged(
    rebuilt: dict[str, _FakeView], caplog: pytest.LogCaptureFixture
) -> None:
    interaction = _interaction()
    interaction.response.edit_message.side_effect = _gone()

    with caplog.at_level(logging.WARNING, logger="discord"):
        await _disable_and_notify(interaction, "gone")

    assert "Could not deliver dead-interaction reply for interaction 7" in caplog.text
    interaction.followup.send.assert_not_awaited()


# ------------------------------------------------------------------ the handler


@pytest.fixture
def handled(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The language of the reply, and what the two ways to answer were asked to do."""
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(dead_interactions, "get_language", AsyncMock(return_value=SupportedLanguage.ENGLISH))
    replace, disable = AsyncMock(), AsyncMock()
    monkeypatch.setattr(dead_interactions, "_replace_message", replace)
    monkeypatch.setattr(dead_interactions, "_disable_and_notify", disable)
    return SimpleNamespace(
        replace=replace, disable=disable, text=translate(SupportedLanguage.ENGLISH, "errors.dead_interaction")
    )


async def test_only_clicks_on_components_are_looked_at(handled: SimpleNamespace) -> None:
    await handle_dead_interaction(_interaction(kind=InteractionType.application_command))

    handled.replace.assert_not_awaited()
    handled.disable.assert_not_awaited()


async def test_a_click_that_something_handles_is_left_to_it(
    handled: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dead_interactions, "_has_live_handler", lambda interaction: True)

    await handle_dead_interaction(_interaction())

    handled.replace.assert_not_awaited()
    handled.disable.assert_not_awaited()


@pytest.fixture
def nothing_handles(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dead_interactions, "_has_live_handler", lambda interaction: False)


async def test_a_dead_message_of_the_embed_builder_keeps_its_content(
    handled: SimpleNamespace, nothing_handles: None
) -> None:
    interaction = _interaction(custom_id="embed:interactive:Hub:back")

    await handle_dead_interaction(interaction)

    handled.disable.assert_awaited_once_with(interaction, handled.text)
    handled.replace.assert_not_awaited()


async def test_a_dead_message_of_components_v2_is_never_replaced_by_text(
    handled: SimpleNamespace, nothing_handles: None
) -> None:
    interaction = _interaction(custom_id="container:x", v2=True)

    await handle_dead_interaction(interaction)

    handled.disable.assert_awaited_once_with(interaction, handled.text)


async def test_any_other_dead_message_is_replaced_by_the_error(handled: SimpleNamespace, nothing_handles: None) -> None:
    interaction = _interaction(custom_id="other:x", v2=False)

    await handle_dead_interaction(interaction)

    handled.replace.assert_awaited_once_with(interaction, handled.text)
    handled.disable.assert_not_awaited()


async def test_a_dead_click_without_a_message_is_replaced_too(handled: SimpleNamespace, nothing_handles: None) -> None:
    interaction = _interaction(custom_id="other:x", message_id=None)

    await handle_dead_interaction(interaction)

    handled.replace.assert_awaited_once()

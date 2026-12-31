from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle
from discord.app_commands import Command
from discord.ui import ActionRow, Button, Container, LayoutView, TextDisplay, View

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.registry import COMPONENT_DESIGNS, DESIGNS
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.entrypoints.commands.design_choice import design as design_module
from features.global_chat.entrypoints.commands.design_choice.custom_design import DESIGN_OPTIONS
from features.global_chat.entrypoints.commands.design_choice.design import show_design
from features.global_chat.previews.status_avatar import AuthorPicture
from tests.global_chat.command_support import patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    runtime.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, None)
    runtime.avatars.picture_of = AsyncMock(return_value=None)
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    return runtime


def _interaction(guild_id: int = 1) -> MagicMock:
    interaction = MagicMock()
    interaction.guild_id = guild_id
    user = SimpleNamespace(
        id=5, name="alice_01", global_name="Alice", display_avatar=MagicMock(), mention="<@5>", status="online"
    )
    user.display_avatar.replace.return_value = SimpleNamespace(url="https://cdn/alice.png")
    interaction.user = user
    interaction.guild.get_member.return_value = user
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _command() -> Command[Any, ..., Any]:
    """The slash command of the admins (for PyCharm a decorated method of the cog is a plain function)."""
    return cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.global_chat_setup))


async def _preview(design: MessageDesign, interaction: MagicMock | None = None) -> tuple[Any, MagicMock]:
    """What the command sends for `design` and the interaction it was asked with."""
    interaction = interaction or _interaction()
    await show_design(interaction, design.value)
    return last_await(interaction.followup.send), interaction


def _buttons(view: LayoutView | View) -> tuple[Button[Any], Button[Any]]:
    """The buttons for yes and for no."""
    confirm, cancel = (child for child in view.walk_children() if isinstance(child, Button))
    return confirm, cancel


def _question(design: MessageDesign) -> str:
    name = translate(GERMAN, f"global_chat.design.names.{design.value}")
    return translate(GERMAN, "global_chat.design.question", name=name.upper())


async def test_a_server_that_is_not_connected_is_told_so(runtime: Any) -> None:
    interaction = _interaction()

    await show_design(interaction, "classic")

    interaction.response.send_message.assert_awaited_once_with(
        translate(GERMAN, "global_chat.design.not_connected"), ephemeral=True
    )
    interaction.followup.send.assert_not_awaited()
    runtime.avatars.picture_of.assert_not_awaited()


async def test_the_preview_of_the_container_shows_a_sample_message_in_the_server_language(runtime: Any) -> None:
    connect(runtime, 1, 10, language=ENGLISH, design=MessageDesign.CLASSIC)

    sent, interaction = await _preview(MessageDesign.CONTAINER)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    view = sent.kwargs["view"]
    assert isinstance(view, LayoutView)
    assert sent.kwargs["ephemeral"] is True and sent.kwargs["files"] == []
    heading, container, row = view.children
    assert isinstance(heading, TextDisplay) and isinstance(container, Container) and isinstance(row, ActionRow)
    assert heading.content == _question(MessageDesign.CONTAINER)  # the admin's language ...
    assert "`CONTAINER` Design" in heading.content
    texts = [child.content for child in container.walk_children() if isinstance(child, TextDisplay)]
    sample = translate(ENGLISH, "global_chat.design.sample.text")
    assert any(sample in text for text in texts)  # ... the message the server's one
    assert any("`👤` › Alice" in text for text in texts)
    confirm, cancel = _buttons(view)
    assert list(row.children) == [confirm, cancel]
    assert (confirm.label, str(confirm.emoji), confirm.disabled, confirm.style) == (
        "Ja, Container verwenden!",
        "✅",
        False,
        ButtonStyle.success,
    )
    assert (cancel.label, str(cancel.emoji), cancel.style) == ("Nein, abbrechen", "✖️", ButtonStyle.danger)
    assert view.timeout == design_module.PREVIEW_TIMEOUT_SECONDS


def _already_used(design: MessageDesign) -> str:
    name = translate(GERMAN, f"global_chat.design.names.{design.value}")
    return translate(GERMAN, "global_chat.design.already_used", name=name)


def _other(design: MessageDesign) -> MessageDesign:
    """A design that is not `design`."""
    return next(other for other in DESIGNS if other is not design)


@pytest.mark.parametrize("design", list(DESIGNS))
async def test_the_design_the_server_has_already_is_answered_with_an_error(runtime: Any, design: MessageDesign) -> None:
    connect(runtime, 1, 10, design=design)
    interaction = _interaction()

    await show_design(interaction, design.value)

    interaction.response.send_message.assert_awaited_once_with(_already_used(design), ephemeral=True)
    interaction.response.defer.assert_not_awaited()
    interaction.followup.send.assert_not_awaited()  # no question and no preview
    runtime.avatars.picture_of.assert_not_awaited()


async def test_the_preview_of_the_classic_design_is_an_embed_with_the_buttons_below(runtime: Any) -> None:
    connect(runtime, 1, 10, language=ENGLISH)

    sent, _ = await _preview(MessageDesign.CLASSIC)

    view = sent.kwargs["view"]
    assert isinstance(view, View)
    assert sent.kwargs["content"] == _question(MessageDesign.CLASSIC)
    (embed,) = sent.kwargs["embeds"]
    assert embed.description is not None
    assert embed.description.startswith(translate(ENGLISH, "global_chat.design.sample.text"))
    confirm, cancel = _buttons(view)
    assert (confirm.label, cancel.label) == ("Ja, Klassisch verwenden!", "Nein, abbrechen")
    assert not confirm.disabled


@pytest.mark.parametrize("design", [design for design in DESIGNS if design is not MessageDesign.PLAIN])
async def test_the_picture_with_the_status_of_the_admin_is_part_of_every_preview(
    runtime: Any, design: MessageDesign
) -> None:
    connect(runtime, 1, 10, design=_other(design))
    picture = AuthorPicture(OutgoingFile("avatar.webp", b"beside"), OutgoingFile("avatar.webp", b"icon"))
    runtime.avatars.picture_of = AsyncMock(return_value=picture)

    sent, _ = await _preview(design)

    (file,) = sent.kwargs["files"]
    assert file.filename == "avatar.webp"
    assert file.fp.read() == (b"icon" if design is MessageDesign.CLASSIC_COMPACT else b"beside")


async def test_the_preview_of_a_plain_message_is_a_code_block_without_addresses(runtime: Any) -> None:
    connect(runtime, 1, 10)
    runtime.avatars.picture_of = AsyncMock(return_value=None)

    sent, _ = await _preview(MessageDesign.PLAIN)

    content = sent.kwargs["content"]
    note = translate(GERMAN, "global_chat.design.plain_note")
    text = translate(ENGLISH, "global_chat.design.sample.text")
    # no quote of an answered message, no address Discord would draw a card for and nothing of the formatting
    header = "📍 Join Server · Message sent by alice_01"
    assert content == f"{_question(MessageDesign.PLAIN)}\n\n{note}\n\n```\nAlice · Home\n{header}\n\n{text}\n```"
    assert sent.kwargs["embeds"] == [] and sent.kwargs["files"] == []


async def test_the_member_of_the_server_is_used_for_the_preview_as_they_have_a_presence(runtime: Any) -> None:
    connect(runtime, 1, 10)
    interaction = _interaction()
    member = SimpleNamespace(**vars(interaction.user))
    interaction.guild.get_member.return_value = member

    await _preview(MessageDesign.CLASSIC, interaction)

    runtime.avatars.picture_of.assert_awaited_once_with(member)


def _notice(press: MagicMock) -> str:
    """The text that took the place of a question of components."""
    edit = last_await(press.response.edit_message)
    assert edit.kwargs["attachments"] == [] and set(edit.kwargs) == {"view", "attachments"}
    (text,) = edit.kwargs["view"].children
    assert isinstance(text, TextDisplay)
    return text.content


async def test_yes_makes_the_design_the_one_of_the_server(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(runtime, 1, 10)
    store = AsyncMock()
    monkeypatch.setattr(design_module, "set_guild_design", store)
    sent, _ = await _preview(MessageDesign.CLASSIC)
    press = _interaction()

    await _buttons(sent.kwargs["view"])[0].callback(press)

    store.assert_awaited_once_with(1, MessageDesign.CLASSIC)
    assert runtime.registry.get(1).design is MessageDesign.CLASSIC
    name = translate(GERMAN, "global_chat.design.names.classic")
    press.response.edit_message.assert_awaited_once_with(
        content=translate(GERMAN, "global_chat.design.saved", name=name), embeds=[], attachments=[], view=None
    )
    assert sent.kwargs["view"].is_finished()


async def test_yes_in_a_question_of_components_puts_the_note_in_its_place(
    runtime: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(runtime, 1, 10, design=MessageDesign.CLASSIC)
    monkeypatch.setattr(design_module, "set_guild_design", AsyncMock())
    sent, _ = await _preview(MessageDesign.CONTAINER)
    press = _interaction()

    await _buttons(sent.kwargs["view"])[0].callback(press)

    assert runtime.registry.get(1).design is MessageDesign.CONTAINER
    name = translate(GERMAN, "global_chat.design.names.container")
    assert _notice(press) == translate(GERMAN, "global_chat.design.saved", name=name)


@pytest.mark.parametrize("design", list(DESIGNS))
async def test_no_leaves_the_design_of_the_server_as_it_is(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, design: MessageDesign
) -> None:
    connect(runtime, 1, 10, design=_other(design))
    store = AsyncMock()
    monkeypatch.setattr(design_module, "set_guild_design", store)
    sent, _ = await _preview(design)
    press = _interaction()

    await _buttons(sent.kwargs["view"])[1].callback(press)

    store.assert_not_awaited()
    assert runtime.registry.get(1).design is _other(design)
    cancelled = translate(GERMAN, "global_chat.design.cancelled")
    if design in COMPONENT_DESIGNS:
        assert _notice(press) == cancelled
    else:
        press.response.edit_message.assert_awaited_once_with(content=cancelled, embeds=[], attachments=[], view=None)


@pytest.mark.parametrize("design", list(DESIGNS))
async def test_yes_for_a_design_that_was_chosen_meanwhile_is_answered_with_an_error(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, design: MessageDesign
) -> None:
    connect(runtime, 1, 10, design=_other(design))
    store = AsyncMock()
    monkeypatch.setattr(design_module, "set_guild_design", store)
    sent, _ = await _preview(design)
    runtime.registry.set_design(1, design)  # by another question or another admin
    press = _interaction()

    await _buttons(sent.kwargs["view"])[0].callback(press)

    store.assert_not_awaited()
    if design in COMPONENT_DESIGNS:
        assert _notice(press) == _already_used(design)
    else:
        press.response.edit_message.assert_awaited_once_with(
            content=_already_used(design), embeds=[], attachments=[], view=None
        )


async def test_a_design_that_cannot_be_stored_is_not_used(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    connect(runtime, 1, 10)
    monkeypatch.setattr(design_module, "set_guild_design", AsyncMock(side_effect=ConnectionError("down")))
    sent, _ = await _preview(MessageDesign.CLASSIC)
    press = _interaction()

    await _buttons(sent.kwargs["view"])[0].callback(press)

    assert runtime.registry.get(1).design is MessageDesign.CONTAINER
    press.response.send_message.assert_awaited_once_with(translate(GERMAN, "global_chat.design.failed"), ephemeral=True)
    press.response.edit_message.assert_not_awaited()  # the question stays, so it can be tried again


def test_only_admins_of_the_server_can_choose_the_design() -> None:
    command = _command()

    assert command.default_permissions is not None and command.default_permissions.manage_guild
    assert command.checks and command.guild_only
    offered = [value for value, _ in DESIGN_OPTIONS]
    # every design that is drawn by the bot, and the one a server builds itself - in any order
    assert sorted(offered) == sorted([*(design.value for design in DESIGNS), "custom"])

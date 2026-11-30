from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import Embed, Member, TextChannel
from discord.ui import Button

from core.discord_api.limits import MAX_EMBED_GLOBAL_TEXT, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import send as container_send
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.modals.content import EmbedColourModal, EmbedTitleDescModal
from features.misc.builder.embed.modals.fields import EmbedFieldModal
from features.misc.builder.embed.modals.media import EmbedAuthorModal, EmbedFooterModal
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.validation import (
    append_error,
    embeds_text_length,
    has_room_for_error,
    text_limit_problem,
    text_over_limit,
)
from features.misc.builder.embed.views import send as embed_send
from tests.interactive.screen_support import only

EN = SupportedLanguage.ENGLISH
DE = SupportedLanguage.GERMAN


def _screen_text(view: discord.ui.LayoutView) -> int:
    """The characters of text in what Discord is sent for the screen (type 10 is a text display)."""

    def walk(part: object) -> int:
        if isinstance(part, dict):
            own = len(part.get("content", "")) if part.get("type") == 10 else 0
            return own + sum(walk(value) for value in part.values())
        if isinstance(part, list):
            return sum(walk(value) for value in part)
        return 0

    return walk(view.to_components())


# ------------------------------------------------------------------ the arithmetic


def test_the_text_of_all_embeds_is_counted_the_way_discord_counts_it() -> None:
    embed = Embed(title="12345", description="1234567890")
    embed.add_field(name="ab", value="cde")
    embed.set_footer(text="foot")
    embed.set_author(name="auth")

    assert embeds_text_length([embed, Embed(description="xyz")]) == 5 + 10 + 2 + 3 + 4 + 4 + 3


def test_the_overflow_is_what_is_above_the_limit_once_a_text_is_replaced() -> None:
    full = [Embed(description="x" * MAX_EMBED_GLOBAL_TEXT)]

    assert text_over_limit(full) == 0
    assert text_over_limit(full, added=1) == 1
    assert text_over_limit(full, removed=100, added=250) == 150
    assert text_over_limit(full, removed=50, added=10) == 0


@pytest.mark.parametrize("language", [EN, DE])
def test_the_error_names_the_limit_and_how_much_is_too_much(language: SupportedLanguage) -> None:
    text = text_limit_problem(language, 1234)

    assert ("6,000" if language is EN else "6.000") in text
    assert ("1,234" if language is EN else "1.234") in text
    assert "{" not in text and "builder." not in text


def test_an_error_box_is_only_added_where_discord_would_take_it() -> None:
    nearly_full = [Embed(description="x" * (MAX_EMBED_GLOBAL_TEXT - 10))]

    assert has_room_for_error(nearly_full, "short")
    assert not has_room_for_error(nearly_full, "this one is longer than ten")
    assert not has_room_for_error([Embed(description="x")] * 10, "no room for an eleventh embed")


async def test_an_error_goes_to_a_reply_of_its_own_when_the_screen_has_no_room_for_it() -> None:
    interaction = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()
    full = [Embed(description="x" * MAX_EMBED_GLOBAL_TEXT)]

    await append_error(interaction, full, MagicMock(), "Too much text")

    interaction.response.edit_message.assert_not_awaited()
    interaction.response.send_message.assert_awaited_once_with("Too much text", ephemeral=True)


# ------------------------------------------------------------------ the embed modals


def _channel() -> MagicMock:
    channel = MagicMock(spec=TextChannel)
    channel.id = 7
    channel.mention = "<#7>"
    channel.permissions_for.return_value = discord.Permissions.all()
    channel.guild.me = MagicMock(spec=Member)
    channel.send = AsyncMock()
    return channel


def _session() -> BuilderSession:
    member = MagicMock(spec=Member)
    member.id = 2
    return BuilderSession(guild_id=1, slashcmd_author_id=2, slashcmd_author=member, slashcmd_channel=_channel(), language=EN)


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.original_response = AsyncMock()
    return interaction


def _text(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _shown_error(interaction: MagicMock) -> str:
    """The text of the error that was shown (as an embed below the screen, or as a reply of its own)."""
    if interaction.response.send_message.await_count:
        return str(interaction.response.send_message.await_args_list[-1].args[0])
    embeds = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    return str(embeds[-1].description)


def _assert_refused(interaction: MagicMock, session: BuilderSession) -> None:
    """The change was not applied and the user was told the text is too long - on a screen Discord takes."""
    assert "Too Much Text" in _shown_error(interaction)
    if interaction.response.edit_message.await_count:
        shown = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
        assert embeds_text_length(shown) <= MAX_EMBED_GLOBAL_TEXT
    assert embeds_text_length(session.embeds) <= MAX_EMBED_GLOBAL_TEXT


async def test_a_description_that_is_too_much_for_the_message_is_refused_in_words() -> None:
    session = _session()
    session.embeds[0].title = "T" * 256
    session.embeds[0].description = "d" * 3900
    session.embeds.append(Embed(description="o" * 1800))
    modal = EmbedTitleDescModal(session)
    modal.name_input = _text("T" * 256)  # type: ignore[assignment]
    modal.description_input = _text("d" * 4000)  # type: ignore[assignment]
    modal.url_input = _text("")  # type: ignore[assignment]
    interaction = _interaction()

    await modal.on_submit(interaction)

    _assert_refused(interaction, session)
    assert session.embeds[0].description == "d" * 3900  # nothing of the rejected input was applied


async def test_a_title_and_description_that_still_fit_are_applied() -> None:
    session = _session()
    session.embeds[0].description = "d" * 3000
    modal = EmbedTitleDescModal(session)
    modal.name_input = _text("Title")  # type: ignore[assignment]
    modal.description_input = _text("d" * 4000)  # type: ignore[assignment]
    modal.url_input = _text("")  # type: ignore[assignment]
    interaction = _interaction()

    await modal.on_submit(interaction)

    assert session.embeds[0].description == "d" * 4000 and session.embeds[0].title == "Title"
    interaction.response.send_message.assert_not_awaited()


async def test_a_field_that_would_be_too_much_is_refused_and_one_that_fits_is_added() -> None:
    session = _session()
    session.embeds[0].description = "d" * 4000
    session.embeds[0].add_field(name="f", value="v" * 1024, inline=False)  # 5025 characters of text

    too_much = EmbedFieldModal(session, None)
    too_much.name_input = _text("n")  # type: ignore[assignment]
    too_much.value_input = _text("v" * 1024)  # type: ignore[assignment]
    too_much.inline_input = _text("no")  # type: ignore[assignment]
    refused = _interaction()
    await too_much.on_submit(refused)

    _assert_refused(refused, session)
    assert len(session.embeds[0].fields) == 1

    fits = EmbedFieldModal(session, None)
    fits.name_input = _text("n")  # type: ignore[assignment]
    fits.value_input = _text("v" * 900)  # type: ignore[assignment]
    fits.inline_input = _text("no")  # type: ignore[assignment]
    accepted = _interaction()
    await fits.on_submit(accepted)

    assert len(session.embeds[0].fields) == 2
    accepted.response.send_message.assert_not_awaited()


async def test_editing_a_field_only_counts_what_it_adds() -> None:
    session = _session()
    session.embeds[0].description = "d" * 4000
    session.embeds[0].add_field(name="f", value="v" * 1000, inline=False)  # 5001
    session.embeds.append(Embed(description="o" * 980))  # 5981 in all

    bigger = EmbedFieldModal(session, 0)  # 24 characters more, but only 19 are left
    bigger.name_input = _text("f")  # type: ignore[assignment]
    bigger.value_input = _text("v" * 1024)  # type: ignore[assignment]
    bigger.inline_input = _text("no")  # type: ignore[assignment]
    refused = _interaction()
    await bigger.on_submit(refused)

    _assert_refused(refused, session)
    assert session.embeds[0].fields[0].value == "v" * 1000

    smaller = EmbedFieldModal(session, 0)
    smaller.name_input = _text("f")  # type: ignore[assignment]
    smaller.value_input = _text("v" * 1018)  # type: ignore[assignment]
    smaller.inline_input = _text("no")  # type: ignore[assignment]
    await smaller.on_submit(_interaction())

    assert session.embeds[0].fields[0].value == "v" * 1018  # 18 more, 19 were left


async def test_a_footer_and_an_author_that_would_be_too_much_are_refused() -> None:
    session = _session()
    session.embeds[0].description = "d" * 3000
    session.embeds.append(Embed(description="o" * 2900))

    footer = EmbedFooterModal(session)
    footer.text_input = _text("f" * 200)  # type: ignore[assignment]
    footer.icon_input = SimpleNamespace(values=[])  # type: ignore[assignment]
    footer_interaction = _interaction()
    await footer.on_submit(footer_interaction)
    _assert_refused(footer_interaction, session)
    assert session.embeds[0].footer.text is None

    author = EmbedAuthorModal(session)
    author.name_input = _text("a" * 200)  # type: ignore[assignment]
    author.url_input = _text("")  # type: ignore[assignment]
    author.icon_input = SimpleNamespace(values=[])  # type: ignore[assignment]
    author_interaction = _interaction()
    await author.on_submit(author_interaction)
    _assert_refused(author_interaction, session)
    assert session.embeds[0].author.name is None


async def test_a_colour_does_not_add_its_placeholder_title_beyond_the_limit() -> None:
    session = _session()
    session.embeds[0].colour = None
    session.embeds.append(Embed(description="o" * MAX_EMBED_GLOBAL_TEXT))
    modal = EmbedColourModal(session)
    modal.colour_input = _text("#ff0000")  # type: ignore[assignment]
    interaction = _interaction()

    await modal.on_submit(interaction)

    _assert_refused(interaction, session)
    assert session.embeds[0].colour is None and session.embeds[0].title is None


# ------------------------------------------------------------------ sending embeds


async def test_embeds_with_too_much_text_are_not_sent_and_not_blamed_on_discord() -> None:
    session = _session()
    channel = cast(MagicMock, session.slashcmd_channel)
    session.embeds[0].description = "d" * 4000
    session.embeds.append(Embed(description="o" * 2500))  # a stored template can hold more than the editor allows
    interaction = _interaction()
    interaction.user = session.slashcmd_author

    await embed_send.SendConfirmView(session).confirm_button.callback(interaction)

    channel.send.assert_not_awaited()
    text = _shown_error(interaction)
    assert "Too Much Text" in text and "500" in text and "Rejected by Discord" not in text


# ------------------------------------------------------------------ the container builder


def _container_session() -> ContainerBuilderSession:
    member = MagicMock(spec=Member)
    member.id = 2
    session = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=member, slashcmd_channel=_channel(), language=EN
    )
    session.components.clear()
    return session


def _add_text(session: ContainerBuilderSession, length: int, letter: str = "x") -> ComponentNode:
    node = ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content=letter * length)
    session.components.append(node)
    return node


@pytest.mark.parametrize("language", [EN, DE])
async def test_a_screen_with_a_full_preview_and_an_error_stays_within_discords_text_limit(
    language: SupportedLanguage,
) -> None:
    session = _container_session()
    session.language = language
    _add_text(session, 2000, "a")
    last = _add_text(session, MAX_V2_TOTAL_TEXT_LENGTH - 2000, "b")

    plain = MainView(session)
    with_error = MainView(session, error="e" * 300)

    assert _screen_text(plain) <= MAX_V2_TOTAL_TEXT_LENGTH
    assert _screen_text(with_error) == MAX_V2_TOTAL_TEXT_LENGTH  # the last text gave way for the error
    assert len(last.content) == MAX_V2_TOTAL_TEXT_LENGTH - 2000  # the message itself is untouched


async def test_the_preview_is_only_shortened_by_what_the_screen_needs() -> None:
    session = _container_session()
    _add_text(session, 1000)

    view = MainView(session, error="e" * 300)
    texts = [child.content for child in view.walk_children() if isinstance(child, discord.ui.TextDisplay)]

    assert "x" * 1000 in texts  # room enough: nothing is cut


async def test_the_container_builder_does_not_send_texts_over_the_limit() -> None:
    session = _container_session()
    _add_text(session, 2000)
    _add_text(session, 2001)  # only a stored template can hold more than the text editor lets in
    channel = cast(MagicMock, session.slashcmd_channel)
    interaction = _interaction()
    view = container_send.SendConfirmView(session)
    confirm = next(child for child in only(Button, view.walk_children()) if str(child.emoji) == "✅")

    await confirm.callback(interaction)

    channel.send.assert_not_awaited()
    shown = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
    assert _screen_text(shown) <= MAX_V2_TOTAL_TEXT_LENGTH
    texts = "\n".join(child.content for child in shown.walk_children() if isinstance(child, discord.ui.TextDisplay))
    assert "Text Too Long" in texts and "Rejected by Discord" not in texts

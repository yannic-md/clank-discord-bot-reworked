from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import ClientUser, Embed, HTTPException, Member, Message, NotFound, TextChannel

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.container import commands as container_commands
from features.misc.builder.container.commands import ContainerBuilder
from features.misc.builder.container.translations import ts
from features.misc.builder.embed import commands as embed_commands
from features.misc.builder.embed.commands import EmbedBuilder

LANGUAGE = SupportedLanguage.ENGLISH
BOT_ID = 99


def _http(cls: type[HTTPException], status: int) -> HTTPException:
    return cls(SimpleNamespace(status=status, reason="reason"), "failed")


def _client() -> MagicMock:
    client = MagicMock()
    client.user = MagicMock(spec=ClientUser)
    client.user.id = BOT_ID
    return client


def _interaction(channel: MagicMock | None = None) -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.guild_id = 1
    interaction.channel = channel or _channel()
    interaction.user = MagicMock(spec=Member)
    interaction.user.id = 5
    interaction.response = MagicMock()
    interaction.response.send_message = AsyncMock()
    interaction.original_response = AsyncMock(return_value="the message")
    interaction.followup = MagicMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _channel(message: MagicMock | Exception | None = None) -> MagicMock:
    channel = MagicMock(spec=TextChannel)
    channel.id = 7
    channel.guild = MagicMock()
    if isinstance(message, Exception):
        channel.fetch_message = AsyncMock(side_effect=message)
    else:
        channel.fetch_message = AsyncMock(return_value=message)
    return channel


def _message(*, author_id: int = BOT_ID, v2: bool = False, content: str = "Hello", embeds: int = 1) -> MagicMock:
    message: Any = MagicMock(spec=Message)
    message.id = 321
    message.author = SimpleNamespace(id=author_id)
    message.content = content
    message.embeds = [Embed(title=f"Embed {number}") for number in range(embeds)]
    message.flags = SimpleNamespace(components_v2=v2)
    return message


@pytest.fixture(autouse=True)
def language(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_commands, "get_language", AsyncMock(return_value=LANGUAGE))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_commands, "get_language", AsyncMock(return_value=LANGUAGE))


# ------------------------------------------------------------------ the embed builder


@pytest.fixture
def stored_items(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """What the embed builder takes over from a message: its stored buttons, and the buttons it imports."""
    record = SimpleNamespace(id=11)
    state = SimpleNamespace(listed=AsyncMock(return_value=[record]), imported=MagicMock(), record=record)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_commands, "list_items_for_message", state.listed)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_commands, "import_rows", state.imported)
    return state


async def _embed_builder(interaction: MagicMock, message_id: str | None = None) -> None:
    await EmbedBuilder.embed_builder.callback(EmbedBuilder(_client()), interaction, message_id)  # type: ignore[call-arg, arg-type]


def _shown(interaction: MagicMock) -> dict[str, object]:
    return interaction.response.send_message.await_args_list[-1].kwargs


async def test_a_new_message_opens_the_builder_with_the_example_text(stored_items: SimpleNamespace) -> None:
    interaction = _interaction()

    await _embed_builder(interaction)

    shown = _shown(interaction)
    assert shown["ephemeral"] is True and shown["content"] == translate(LANGUAGE, "builder.embed.main.default_content")
    view = shown["view"]
    assert view.message == "the message" and view.session.edit_mode is False  # type: ignore[attr-defined]
    assert view.session.target_message is None  # type: ignore[attr-defined]
    stored_items.imported.assert_not_called()
    assert interaction.channel.fetch_message.await_count == 0


@pytest.mark.parametrize("error", [ValueError("not a number"), _http(NotFound, 404), _http(HTTPException, 500)])
async def test_a_message_that_cannot_be_found_is_told_and_nothing_opens(
    stored_items: SimpleNamespace, error: Exception
) -> None:
    interaction = _interaction(_channel(error))

    await _embed_builder(interaction, "123")

    interaction.response.send_message.assert_awaited_once_with(
        translate(LANGUAGE, "builder.errors.message_not_found"), ephemeral=True
    )


async def test_an_id_that_is_no_number_is_a_message_that_cannot_be_found(stored_items: SimpleNamespace) -> None:
    interaction = _interaction()

    await _embed_builder(interaction, "abc")

    assert interaction.response.send_message.await_args_list[-1].args[0] == translate(
        LANGUAGE, "builder.errors.message_not_found"
    )


async def test_a_message_of_the_bot_is_edited_with_its_text_embeds_and_buttons(stored_items: SimpleNamespace) -> None:
    message = _message(author_id=BOT_ID, content="Hi", embeds=2)
    interaction = _interaction(_channel(message))

    await _embed_builder(interaction, "321")

    session = _shown(interaction)["view"].session  # type: ignore[attr-defined]
    assert session.edit_mode is True and session.target_message is message
    assert session.content == "Hi" and [embed.title for embed in session.embeds] == ["Embed 0", "Embed 1"]
    stored_items.listed.assert_awaited_once_with(321)
    stored_items.imported.assert_called_once_with(session, message, {11: stored_items.record})


async def test_a_message_of_somebody_else_is_copied_into_a_new_one_with_only_its_link_buttons(
    stored_items: SimpleNamespace,
) -> None:
    message = _message(author_id=1234)
    interaction = _interaction(_channel(message))

    await _embed_builder(interaction, "321")

    session = _shown(interaction)["view"].session  # type: ignore[attr-defined]
    assert session.edit_mode is False and session.content == "Hello"
    stored_items.listed.assert_not_awaited()  # their buttons are not ours: nothing stored to take over
    stored_items.imported.assert_called_once_with(session, message, {})


async def test_a_message_of_components_v2_opens_the_empty_builder(stored_items: SimpleNamespace) -> None:
    interaction = _interaction(_channel(_message(v2=True)))

    await _embed_builder(interaction, "321")

    shown = _shown(interaction)
    assert shown["content"] == translate(LANGUAGE, "builder.embed.main.default_content")
    assert shown["view"].session.target_message is None  # type: ignore[attr-defined]
    stored_items.imported.assert_not_called()


async def test_the_embed_builder_is_registered_with_the_bot() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await embed_commands.setup(client)

    assert isinstance(client.add_cog.await_args_list[-1].args[0], EmbedBuilder)


# ------------------------------------------------------------------ the container builder


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """What loading a message into the session of the container builder answers: no fatal error, no notice."""
    mock = AsyncMock(return_value=(None, None))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_commands, "load_message_into_session", mock)
    return mock


async def _container_builder(interaction: MagicMock, message_id: str | None = None) -> None:
    await ContainerBuilder.container_builder.callback(ContainerBuilder(_client()), interaction, message_id)  # type: ignore[call-arg, arg-type]


async def test_a_new_container_message_opens_the_empty_builder(loaded: AsyncMock) -> None:
    interaction = _interaction()

    await _container_builder(interaction)

    shown = _shown(interaction)
    assert shown["ephemeral"] is True and shown["view"].message == "the message"  # type: ignore[attr-defined]
    loaded.assert_not_awaited()


@pytest.mark.parametrize("error", [_http(NotFound, 404), _http(HTTPException, 500)])
async def test_a_container_message_that_cannot_be_found_is_told(loaded: AsyncMock, error: Exception) -> None:
    interaction = _interaction(_channel(error))

    await _container_builder(interaction, "123")

    interaction.response.send_message.assert_awaited_once_with(ts(LANGUAGE, "errors.message_not_found"), ephemeral=True)
    loaded.assert_not_awaited()


async def test_an_id_that_is_no_number_is_no_container_message_either(loaded: AsyncMock) -> None:
    interaction = _interaction()

    await _container_builder(interaction, "abc")

    assert interaction.response.send_message.await_args_list[-1].args[0] == ts(LANGUAGE, "errors.message_not_found")


async def test_a_message_is_loaded_into_the_session_and_its_notice_is_shown(loaded: AsyncMock) -> None:
    message = _message()
    loaded.return_value = (None, "5 components were taken over")
    interaction = _interaction(_channel(message))

    await _container_builder(interaction, "321")

    session, loaded_message, bot_id = loaded.await_args_list[-1].args
    assert loaded_message is message and bot_id == BOT_ID  # the bot's own messages are edited in place
    view = _shown(interaction)["view"]
    assert view.session is session  # type: ignore[attr-defined]
    assert "5 components were taken over" in " ".join(
        getattr(child, "content", "")
        for child in view.walk_children()  # type: ignore[attr-defined]
    )


async def test_a_message_that_cannot_be_loaded_says_why_and_opens_nothing(loaded: AsyncMock) -> None:
    loaded.return_value = ("This message cannot be edited", None)
    interaction = _interaction(_channel(_message()))

    await _container_builder(interaction, "321")

    interaction.response.send_message.assert_awaited_once_with("This message cannot be edited", ephemeral=True)


async def test_a_status_that_does_not_fit_on_the_screen_is_sent_as_a_follow_up(
    loaded: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[object] = []

    async def overflow(_: object, view: object) -> None:
        sent.append(view)

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_commands, "send_overflow_notes", overflow)
    interaction = _interaction()

    await _container_builder(interaction)

    assert sent == [_shown(interaction)["view"]]


async def test_the_container_builder_is_registered_with_the_bot() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await container_commands.setup(client)

    assert isinstance(client.add_cog.await_args_list[-1].args[0], ContainerBuilder)

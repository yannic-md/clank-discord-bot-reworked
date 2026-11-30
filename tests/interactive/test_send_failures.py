from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import HTTPException, Member, NotFound, Permissions, TextChannel
from discord.ui import Button

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import send as container_send
from features.misc.builder.discord_errors import rejection_problems, send_problem_text
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item
from features.misc.builder.embed.views import send as embed_send
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.persistence.store import Persisted
from features.misc.builder.session import WebhookSender
from tests.interactive.screen_support import only

EN = SupportedLanguage.ENGLISH
DE = SupportedLanguage.GERMAN


def _error(status: int, code: int, text: str) -> HTTPException:
    response = SimpleNamespace(status=status, reason="x")
    error = HTTPException(response, {"code": code, "message": text})
    return error


INVALID_EMOJI = _error(
    400,
    50035,
    "Invalid Form Body\n"
    "In components.0.components.2.emoji.name: Invalid emoji\n"
    "In components.1.components.0.url: Not a well formed URL.",
)


# ------------------------------------------------------------------ the texts


def test_the_parts_discord_refused_are_named() -> None:
    assert rejection_problems(EN, INVALID_EMOJI) == ["Emoji: Invalid emoji", "Link: Not a well formed URL."]
    assert rejection_problems(DE, INVALID_EMOJI) == ["Emoji: Invalid emoji", "Link: Not a well formed URL."]


def test_only_a_few_problems_are_listed_each_once() -> None:
    lines = "\n".join(f"In embeds.0.fields.{n}.value: Too long" for n in range(8))

    problems = rejection_problems(EN, _error(400, 50035, f"Invalid Form Body\n{lines}"))

    assert problems == ["Value: Too long"]  # the same problem of eight fields is one line

    distinct = "\n".join(f"In components.{n}.components.0.url: Problem {n}" for n in range(8))
    assert len(rejection_problems(EN, _error(400, 50035, f"Invalid Form Body\n{distinct}"))) == 3


@pytest.mark.parametrize("language", [EN, DE])
def test_a_refused_message_is_explained_in_both_languages(language: SupportedLanguage) -> None:
    text = send_problem_text(language, INVALID_EMOJI)

    assert text is not None and "Invalid emoji" in text and "builder." not in text and "{" not in text


def test_a_refusal_without_details_still_says_something() -> None:
    text = send_problem_text(EN, _error(400, 50035, "Invalid Form Body"))

    assert text is not None and "names no reason" in text


def test_a_channel_that_is_gone_is_explained() -> None:
    text = send_problem_text(EN, _error(404, 10003, "Unknown Channel"))

    assert text is not None and "no longer exists" in text


@pytest.mark.parametrize(("status", "code"), [(500, 0), (403, 50013), (429, 0), (400, 50006), (404, 10008)])
def test_what_nobody_could_have_seen_coming_is_left_to_the_error_handler(status: int, code: int) -> None:
    assert send_problem_text(EN, _error(status, code, "Something else")) is None


# ------------------------------------------------------------------ the embed builder


def _channel() -> MagicMock:
    channel = MagicMock(spec=TextChannel)
    channel.id = 7
    channel.mention = "<#7>"
    channel.permissions_for.return_value = Permissions.all()
    channel.guild.me = MagicMock(spec=Member)
    channel.send = AsyncMock()
    return channel


def _interaction(member: Member) -> MagicMock:
    interaction = MagicMock()
    interaction.user = member
    interaction.response.edit_message = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


# noinspection PyUnresolvedReferences
@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database calls of the send path, recorded instead of made."""

    async def persist(_library: object, placed: list, **_: object) -> Persisted:
        """Give the buttons that run actions the id of a row, as storing them would."""
        stored = [draft for draft in placed if not draft.is_link]
        for draft in stored:
            draft.db_id = draft.id + 100
        ids = [draft.db_id for draft in stored]
        return Persisted(all_ids=ids, new_ids=ids)

    calls = SimpleNamespace(rollback=AsyncMock(), attach=AsyncMock(), persist=persist)
    for module in (embed_send, container_send):
        monkeypatch.setattr(module, "persist_items", calls.persist)
        monkeypatch.setattr(module, "rollback", calls.rollback)
        monkeypatch.setattr(module, "attach", calls.attach)
    return calls


def _embed_session(channel: MagicMock) -> BuilderSession:
    member = MagicMock(spec=Member)
    member.id = 2
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=member, slashcmd_channel=channel, language=EN, content="Hi"
    )
    button = session.library.new_draft(DraftKind.BUTTON, label="Go")
    assert place_item(session, button, "new_row") is None
    return session


async def _confirm_embed(session: BuilderSession) -> MagicMock:
    interaction = _interaction(session.slashcmd_author)
    await embed_send.SendConfirmView(session).confirm_button.callback(interaction)
    return interaction


async def test_the_embed_builder_shows_what_discord_refused_and_rolls_back(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = INVALID_EMOJI
    session = _embed_session(channel)

    interaction = await _confirm_embed(session)

    stored.rollback.assert_awaited_once()
    stored.attach.assert_not_awaited()
    shown = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert any("Invalid emoji" in (embed.description or "") for embed in shown)  # the reason, on the screen


async def test_the_embed_builder_explains_a_channel_that_is_gone(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = NotFound(
        SimpleNamespace(status=404, reason="x"), {"code": 10003, "message": "Unknown Channel"}
    )
    session = _embed_session(channel)

    interaction = await _confirm_embed(session)

    stored.rollback.assert_awaited_once()
    shown = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert any("no longer exists" in (embed.description or "") for embed in shown)


async def test_the_embed_builder_still_raises_what_it_cannot_explain(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = _error(500, 0, "Internal Server Error")
    session = _embed_session(channel)

    with pytest.raises(HTTPException):
        await _confirm_embed(session)

    stored.rollback.assert_awaited_once()  # even then nothing is left in the database


@pytest.mark.parametrize(("status", "code"), [(401, 50027), (404, 10015)])
async def test_a_webhook_that_cannot_be_used_is_reported_and_forgotten(
    stored: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, status: int, code: int
) -> None:
    channel = _channel()
    session = _embed_session(channel)
    session.webhook = WebhookSender(username="Clank")
    session.library.items.clear()
    session.button_rows.clear()
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    assert place_item(session, link, "new_row") is None
    webhook = MagicMock()
    webhook.send = AsyncMock(side_effect=_error(status, code, "Webhook problem"))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_send, "resolve_send_webhook", AsyncMock(return_value=webhook))

    interaction = await _confirm_embed(session)

    shown = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert any("webhook" in (embed.description or "").lower() for embed in shown)
    assert not session.webhook.enabled  # it is no longer treated as a configured sender
    stored.rollback.assert_awaited_once()


async def test_saving_over_a_message_shows_what_discord_refused(stored: SimpleNamespace) -> None:
    channel = _channel()
    session = _embed_session(channel)
    message = MagicMock(spec=discord.Message)
    message.id = 9
    message.channel = channel
    message.edit = AsyncMock(side_effect=INVALID_EMOJI)
    session.target_message, session.edit_mode = message, True
    interaction = _interaction(session.slashcmd_author)
    view = embed_send.SendConfirmView(session)

    await embed_send.save_message_changes(interaction, session, view)

    stored.rollback.assert_awaited_once()
    shown = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert any("Invalid emoji" in (embed.description or "") for embed in shown)


# ------------------------------------------------------------------ the container builder


def _container_session(channel: MagicMock) -> ContainerBuilderSession:
    member = MagicMock(spec=Member)
    member.id = 2
    return ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=member, slashcmd_channel=channel, language=EN
    )


def _texts(interaction: MagicMock) -> str:
    view = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, discord.ui.TextDisplay))


async def _confirm_container(session: ContainerBuilderSession) -> MagicMock:
    view = container_send.SendConfirmView(session)
    confirm = next(child for child in only(Button, view.walk_children()) if str(child.emoji) == "✅")
    interaction = _interaction(session.slashcmd_author)
    await confirm.callback(interaction)
    return interaction


async def test_the_container_builder_shows_what_discord_refused_and_rolls_back(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = INVALID_EMOJI
    session = _container_session(channel)

    interaction = await _confirm_container(session)

    stored.rollback.assert_awaited_once()
    stored.attach.assert_not_awaited()
    assert "Invalid emoji" in _texts(interaction)


async def test_the_container_builder_explains_a_channel_that_is_gone(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = NotFound(
        SimpleNamespace(status=404, reason="x"), {"code": 10003, "message": "Unknown Channel"}
    )
    session = _container_session(channel)

    interaction = await _confirm_container(session)

    assert "no longer exists" in _texts(interaction)


async def test_the_container_builder_still_raises_what_it_cannot_explain(stored: SimpleNamespace) -> None:
    channel = _channel()
    channel.send.side_effect = _error(500, 0, "Internal Server Error")

    with pytest.raises(HTTPException):
        await _confirm_container(_container_session(channel))

    stored.rollback.assert_awaited_once()


@pytest.mark.parametrize(("status", "code"), [(401, 50027), (404, 10015)])
async def test_a_container_webhook_that_cannot_be_used_is_reported(
    stored: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, status: int, code: int
) -> None:
    from features.misc.builder.container.util import webhook as container_webhook

    channel = _channel()
    session = _container_session(channel)
    session.webhook = WebhookSender(username="Clank")
    hook = MagicMock()
    hook.send = AsyncMock(side_effect=_error(status, code, "Webhook problem"))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_webhook, "resolve_send_webhook", AsyncMock(return_value=hook))

    interaction = await _confirm_container(session)

    assert "webhook" in _texts(interaction).lower()
    assert not session.webhook.enabled
    stored.rollback.assert_awaited_once()

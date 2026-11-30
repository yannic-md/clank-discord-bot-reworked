from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Embed, Forbidden, HTTPException, Member, Message, NotFound, TextChannel
from discord.utils import MISSING

from core.discord_api.limits import MAX_EMBED_COUNT
from core.i18n.translator import translate
from features.misc.builder.discord_errors import send_problem_text
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item
from features.misc.builder.embed.validation import text_limit_problem
from features.misc.builder.embed.views import send as send_module
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.send import SendConfirmView, placed_drafts, save_message_changes
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.persistence.store import Persisted
from features.misc.builder.session import WebhookSender
from features.misc.builder.validation import format_missing_permissions, get_channel_placeholder
from features.misc.builder.webhook import webhook_forbidden_text, webhook_invalid_text, webhook_limit_text
from tests.interactive.screen_support import LANGUAGE, click_button, embed_session, make_interaction, shown_view
from tests.shared_support import a_stored_button, assert_back_to_sending, fake_persistence


def _tr(key: str, **kwargs: Any) -> str:
    return translate(LANGUAGE, key, **kwargs)


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _permissions(
    *, view_channel: bool = True, send_messages: bool = True, embed_links: bool = True, mention_everyone: bool = True
) -> SimpleNamespace:
    return SimpleNamespace(
        view_channel=view_channel,
        send_messages=send_messages,
        embed_links=embed_links,
        mention_everyone=mention_everyone,
        manage_webhooks=True,
    )


def _sent_message(channel_id: int = 7) -> SimpleNamespace:
    return SimpleNamespace(channel=SimpleNamespace(id=channel_id), id=55, jump_url="https://discord.com/channels/1/7/55")


def _channel(channel_id: int = 7) -> MagicMock:
    channel = MagicMock(spec=TextChannel)
    channel.id = channel_id
    channel.mention = f"<#{channel_id}>"
    channel.send = AsyncMock(return_value=_sent_message(channel_id))
    channel.guild = MagicMock()
    channel.guild.me = MagicMock(spec=Member)
    channel.guild.member_count = 1500
    channel.guild.get_role = lambda role_id: None
    channel.permissions_for = MagicMock(return_value=_permissions())
    return channel


class _Setup(SimpleNamespace):
    """A session with a channel that records what is sent to it, and the persistence of the buttons replaced."""

    session: BuilderSession
    channel: MagicMock
    persisted: Persisted
    persist: AsyncMock
    rollback: AsyncMock
    attach: AsyncMock


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> _Setup:
    session, channel = embed_session(), _channel()
    session.content = "Hello"
    session.slashcmd_channel = channel
    session.slashcmd_author = MagicMock(spec=Member)

    store = fake_persistence(monkeypatch, send_module)
    return _Setup(
        session=session,
        channel=channel,
        persisted=store.persisted,
        persist=store.persist,
        rollback=store.rollback,
        attach=store.attach,
    )


async def _confirm(setup: _Setup) -> MagicMock:
    return await click_button(SendConfirmView(setup.session), _tr("builder.buttons.confirm_yes"))


def _ref(setup: _Setup) -> str:
    return get_channel_placeholder(LANGUAGE, setup.channel, setup.channel.id)


def _error(interaction: MagicMock) -> str | None:
    return interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1].description


def _description(setup: _Setup) -> str:
    return SendConfirmView(setup.session).info_embed.description or ""


def _place(session: BuilderSession, kind: DraftKind = DraftKind.BUTTON) -> None:
    draft = (
        session.library.new_draft(kind, label="Docs", url="https://example.com")
        if kind is DraftKind.LINK
        else session.library.new_draft(kind, label="Gamer")
    )
    assert place_item(session, draft, "new_row") is None


# ------------------------------------------------------------------ the confirmation screen


def test_the_screen_says_where_the_message_goes(setup: _Setup) -> None:
    assert "<#7>" in _description(setup)


def test_the_screen_names_the_sender_when_a_webhook_is_used(setup: _Setup) -> None:
    setup.session.webhook = WebhookSender(username="Name")
    assert _tr("builder.info.send_confirm.webhook_notice", username="Name") in _description(setup)

    setup.session.webhook = WebhookSender(webhook_url="https://hook")
    assert _tr("builder.info.send_confirm.webhook_notice", username="—") in _description(setup)


def test_the_avatar_of_the_sender_is_shown_next_to_the_description(setup: _Setup) -> None:
    setup.session.webhook = WebhookSender(username="Name", avatar_url="https://cdn.example/a.png")

    assert SendConfirmView(setup.session).info_embed.thumbnail.url == "https://cdn.example/a.png"


def test_a_message_that_pings_everyone_warns_a_person_who_may_not(setup: _Setup) -> None:
    setup.session.content = "Hello @everyone and <@&5>"
    warning = _tr("builder.info.send_confirm.mention_permission_warning")
    setup.channel.permissions_for.return_value = _permissions(mention_everyone=False)

    description = _description(setup)

    assert warning in description
    assert _tr("builder.embed.info.send_confirm.everyone_notice", users="1,500") not in description  # it pings nobody

    setup.channel.permissions_for.return_value = _permissions(mention_everyone=True)
    assert warning not in _description(setup)


def test_everyone_is_counted_and_here_only_reaches_those_online(setup: _Setup) -> None:
    setup.session.content = "@everyone"
    assert _tr("builder.embed.info.send_confirm.everyone_notice", users="1,500") in _description(setup)

    setup.session.content = "@here"
    many = _tr("builder.embed.placeholders.many")
    assert _tr("builder.embed.info.send_confirm.everyone_notice", users=many) in _description(setup)


def test_the_roles_and_users_a_message_pings_are_listed(setup: _Setup) -> None:
    roles = {5: SimpleNamespace(mention="<@&5>", members=[1, 2, 3]), 6: SimpleNamespace(mention="<@&6>", members=[])}
    setup.channel.guild.get_role = lambda role_id: roles.get(role_id)
    setup.session.content = "<@&5> <@&6> <@&7> <@1> <@2>"

    description = _description(setup)

    assert (
        "<@&5> (`3` User)" in description
        and "<@&6> (`0` User)" in description
        and "<@&7>" not in description.split("\n")[-2]
    )
    assert _tr("builder.embed.info.send_confirm.mentions_notice", count=2, amount="2") in description


def test_a_message_without_mentions_has_nothing_to_announce(setup: _Setup) -> None:
    assert _description(setup).count("\n") == 1  # the channel, and nothing below it


def test_a_channel_that_has_no_guild_has_no_roles_to_list() -> None:
    session = embed_session()
    session.content = "<@&5>"
    session.slashcmd_channel = SimpleNamespace(  # type: ignore[assignment]
        mention="<#1>", permissions_for=lambda member: _permissions()
    )

    assert "<#1>" in (SendConfirmView(session).info_embed.description or "")


# ------------------------------------------------------------------ confirming


async def test_without_anything_to_send_the_main_screen_asks_for_something(setup: _Setup) -> None:
    setup.session.content = ""

    interaction = await _confirm(setup)

    assert _error(interaction) == _tr("builder.embed.errors.nothing_to_send")
    setup.channel.send.assert_not_awaited()


async def test_a_person_who_may_not_write_in_the_channel_cannot_send(setup: _Setup) -> None:
    bot = setup.channel.guild.me
    setup.channel.permissions_for.side_effect = lambda member: _permissions(send_messages=member is bot)

    interaction = await _confirm(setup)

    expected = _tr(
        "builder.errors.user_permission_missing",
        channel=_ref(setup),
        permissions=format_missing_permissions(LANGUAGE, ["send_messages"]),
    )
    assert _error(interaction) == expected
    setup.channel.send.assert_not_awaited()


async def test_a_bot_that_may_not_write_in_the_channel_cannot_send(setup: _Setup) -> None:
    bot = setup.channel.guild.me
    setup.channel.permissions_for.side_effect = lambda member: _permissions(view_channel=member is not bot)

    interaction = await _confirm(setup)

    expected = _tr(
        "builder.errors.bot_permission_missing",
        channel=_ref(setup),
        permissions=format_missing_permissions(LANGUAGE, ["view_channel"]),
    )
    assert _error(interaction) == expected


async def test_embeds_need_the_permission_to_embed_links_and_a_plain_text_does_not(setup: _Setup) -> None:
    bot = setup.channel.guild.me
    setup.channel.permissions_for.side_effect = lambda member: _permissions(embed_links=member is not bot)

    await _confirm(setup)
    setup.channel.send.assert_awaited_once()  # the text alone was sent

    setup.session.embeds[:] = [Embed(title="With an embed")]
    with_embed = await _confirm(setup)
    expected = _tr(
        "builder.errors.bot_permission_missing",
        channel=_ref(setup),
        permissions=format_missing_permissions(LANGUAGE, ["embed_links"]),
    )
    assert _error(with_embed) == expected


async def test_a_message_with_more_text_than_discord_takes_is_refused(setup: _Setup) -> None:
    setup.session.embeds[:] = [Embed(description="x" * 4000), Embed(description="x" * 4000)]

    interaction = await _confirm(setup)

    assert _error(interaction) == text_limit_problem(LANGUAGE, 2000)
    setup.persist.assert_not_awaited()


async def test_buttons_that_run_actions_cannot_be_sent_through_a_webhook(setup: _Setup) -> None:
    _place(setup.session)  # the editor keeps these apart; this is the safety net for a mix that got through anyway
    setup.session.webhook = WebhookSender(username="Name")

    interaction = await _confirm(setup)

    assert _error(interaction) == _tr("builder.embed.errors.placement_webhook")
    setup.persist.assert_not_awaited()


async def test_a_message_that_the_buttons_make_unsendable_is_explained(
    setup: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "sendable_problem", lambda language, placed, library: "Two replies")

    interaction = await _confirm(setup)

    assert _error(interaction) == "Two replies"
    setup.channel.send.assert_not_awaited()


async def test_a_message_is_sent_to_the_channel_and_its_buttons_are_attached_to_it(setup: _Setup) -> None:
    setup.session.embeds[:] = [Embed(), Embed(title="Filled")]
    view = SendConfirmView(setup.session)

    interaction = await click_button(view, _tr("builder.buttons.confirm_yes"))

    sent = setup.channel.send.await_args_list[-1].kwargs
    assert sent["content"] == "Hello" and [embed.title for embed in sent["embeds"]] == ["Filled"]
    setup.attach.assert_awaited_once_with(setup.session.library, setup.persisted, channel_id=7, message_id=55)
    success = interaction.response.edit_message.await_args_list[-1].kwargs
    assert success["view"] is None and success["content"] is None
    assert success["embeds"][0].description == _tr("builder.info.success.sent")  # in the same channel: no link
    assert view.is_finished()
    setup.rollback.assert_not_awaited()


async def test_the_real_buttons_go_with_the_message(setup: _Setup) -> None:
    _place(setup.session, DraftKind.LINK)

    await _confirm(setup)

    assert len(setup.channel.send.await_args_list[-1].kwargs["view"].children) == 1


async def test_a_message_sent_to_another_channel_links_to_it(setup: _Setup) -> None:
    elsewhere = _channel(8)
    setup.session.channel = elsewhere

    interaction = await _confirm(setup)

    assert "https://discord.com/channels/1/7/55" in (
        interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][0].description or ""
    )
    elsewhere.send.assert_awaited_once()


async def test_a_message_that_discord_refuses_for_a_reason_is_explained(setup: _Setup) -> None:
    refusal = HTTPException(_response(404), {"code": 10003, "message": "Unknown Channel"})
    setup.channel.send.side_effect = refusal

    interaction = await _confirm(setup)

    assert _error(interaction) == send_problem_text(LANGUAGE, refusal)
    setup.rollback.assert_awaited_once()


async def test_an_error_nobody_could_have_seen_coming_is_raised_after_the_buttons_were_taken_back(setup: _Setup) -> None:
    setup.channel.send.side_effect = HTTPException(_response(500), "boom")

    with pytest.raises(HTTPException):
        await _confirm(setup)

    setup.rollback.assert_awaited_once()


async def test_any_other_failure_takes_the_buttons_back_too(setup: _Setup) -> None:
    setup.channel.send.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await _confirm(setup)

    setup.rollback.assert_awaited_once()


async def test_going_back_leads_to_the_main_screen(setup: _Setup) -> None:
    interaction = await click_button(SendConfirmView(setup.session), _tr("builder.buttons.confirm_no"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


def test_the_buttons_in_the_rows_are_listed_in_order(setup: _Setup) -> None:
    _place(setup.session, DraftKind.LINK)
    _place(setup.session, DraftKind.BUTTON)
    setup.session.button_rows.append([999])  # one that is no longer in the library is left out

    assert [draft.label for draft in placed_drafts(setup.session)] == ["Docs", "Gamer"]


# ------------------------------------------------------------------ sending through a webhook


@pytest.fixture
def hook(setup: _Setup, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    setup.session.webhook = WebhookSender(username="Name", avatar_url="https://cdn.example/a.png")
    webhook = SimpleNamespace(send=AsyncMock(return_value=_sent_message()))
    resolve = AsyncMock(return_value=webhook)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "resolve_send_webhook", resolve)
    return SimpleNamespace(webhook=webhook, resolve=resolve)


async def test_a_message_is_sent_through_the_webhook_with_the_identity_of_the_sender(
    setup: _Setup, hook: SimpleNamespace
) -> None:
    interaction = await _confirm(setup)

    sent = hook.webhook.send.await_args_list[-1].kwargs
    assert sent["wait"] is True and sent["username"] == "Name" and sent["avatar_url"] == "https://cdn.example/a.png"
    assert sent["content"] == "Hello"
    setup.channel.send.assert_not_awaited()
    setup.attach.assert_awaited_once()
    assert interaction.response.edit_message.await_args_list[-1].kwargs["view"] is None


async def test_a_message_through_a_webhook_without_text_sends_none(setup: _Setup, hook: SimpleNamespace) -> None:
    setup.session.content = ""
    setup.session.embeds[:] = [Embed(title="Filled")]

    await _confirm(setup)

    assert (
        hook.webhook.send.await_args_list[-1].kwargs["content"] is MISSING
    )  # not sent at all, rather than as an empty text


async def test_a_bot_that_may_not_manage_webhooks_is_told_so(setup: _Setup, hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = Forbidden(_response(403), "Missing Permissions")

    interaction = await _confirm(setup)

    assert _error(interaction) == webhook_forbidden_text(setup.session, setup.channel)
    setup.rollback.assert_awaited_once_with(setup.session.library, setup.persisted)
    setup.attach.assert_not_awaited()


async def test_a_channel_that_has_all_the_webhooks_it_may_is_told_so(setup: _Setup, hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = HTTPException(
        _response(400), {"code": 30007, "message": "Maximum number of webhooks reached"}
    )

    interaction = await _confirm(setup)

    assert _error(interaction) == webhook_limit_text(setup.session, setup.channel)


async def test_any_other_error_while_finding_the_webhook_is_raised(setup: _Setup, hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = HTTPException(_response(500), {"code": 0, "message": "boom"})

    with pytest.raises(HTTPException):
        await _confirm(setup)

    setup.rollback.assert_awaited_once()


@pytest.mark.parametrize("status", [401, 404])
async def test_a_webhook_that_does_not_exist_any_more_is_given_up(setup: _Setup, hook: SimpleNamespace, status: int) -> None:
    hook.webhook.send.side_effect = HTTPException(_response(status), "Unknown Webhook")

    interaction = await _confirm(setup)

    assert _error(interaction) == webhook_invalid_text(LANGUAGE)
    assert setup.session.webhook == WebhookSender()  # no longer treated as a configured identity
    setup.rollback.assert_awaited_once()


async def test_any_other_error_while_sending_through_the_webhook_is_raised(setup: _Setup, hook: SimpleNamespace) -> None:
    hook.webhook.send.side_effect = HTTPException(_response(500), "boom")

    with pytest.raises(HTTPException):
        await _confirm(setup)


# ------------------------------------------------------------------ the bot's own permissions


async def test_where_the_bot_is_not_a_member_there_is_nothing_to_check(setup: _Setup) -> None:
    view, interaction = SendConfirmView(setup.session), make_interaction()
    setup.channel.guild.me = None

    assert (
        await send_module._has_bot_channel_send_perms(interaction, setup.session, setup.channel, view, has_embeds=True)
        is True
    )


async def test_a_channel_without_a_guild_has_nothing_to_check(setup: _Setup) -> None:
    view, interaction = SendConfirmView(setup.session), make_interaction()

    assert (
        await send_module._has_bot_channel_send_perms(interaction, setup.session, SimpleNamespace(), view, has_embeds=True)  # type: ignore[arg-type]
        is True
    )


# ------------------------------------------------------------------ saving changes to a message that was sent


@pytest.fixture
def editing(setup: _Setup) -> _Setup:
    message = MagicMock(spec=Message)
    message.id = 55
    message.channel = setup.channel
    message.edit = AsyncMock()
    setup.session.target_message = message
    setup.session.edit_mode = True
    setup.message = message
    return setup


async def _save(setup: _Setup) -> tuple[MagicMock, EmbedBuilderGUI]:
    view = EmbedBuilderGUI(setup.session)
    interaction = make_interaction()
    await save_message_changes(interaction, setup.session, view)
    return interaction, view


async def test_nothing_is_saved_without_anything_to_save(editing: _Setup) -> None:
    editing.session.content = ""

    interaction, _ = await _save(editing)

    assert _error(interaction) == _tr("builder.embed.errors.nothing_to_send")
    editing.message.edit.assert_not_awaited()


async def test_nothing_is_saved_when_the_bot_may_not_write_in_the_channel(editing: _Setup) -> None:
    editing.channel.permissions_for.return_value = _permissions(send_messages=False)

    interaction, _ = await _save(editing)

    expected = _tr(
        "builder.errors.bot_permission_missing",
        channel=_ref(editing),
        permissions=format_missing_permissions(LANGUAGE, ["send_messages"]),
    )
    assert _error(interaction) == expected


async def test_nothing_is_saved_when_the_buttons_make_the_message_unsendable(
    editing: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "sendable_problem", lambda language, placed, library: "Two replies")

    interaction, _ = await _save(editing)

    assert _error(interaction) == "Two replies"


async def test_nothing_is_saved_when_there_is_more_text_than_discord_takes(editing: _Setup) -> None:
    editing.session.embeds[:] = [Embed(description="x" * 4000), Embed(description="x" * 4000)]
    view, interaction = EmbedBuilderGUI(editing.session), make_interaction()
    interaction.response.send_message = AsyncMock()  # the screen itself is full: the problem cannot be added to it

    await save_message_changes(interaction, editing.session, view)

    interaction.response.send_message.assert_awaited_once_with(text_limit_problem(LANGUAGE, 2000), ephemeral=True)
    editing.persist.assert_not_awaited()


async def test_the_changes_are_written_to_the_message_and_the_buttons_are_attached(editing: _Setup) -> None:
    interaction, view = await _save(editing)

    editing.message.edit.assert_awaited_once()
    assert editing.message.edit.await_args_list[-1].kwargs["content"] == "Hello"
    editing.attach.assert_awaited_once_with(editing.session.library, editing.persisted, channel_id=7, message_id=55)
    success = interaction.response.edit_message.await_args_list[-1].kwargs
    assert success["embeds"][0].description == _tr("builder.info.success.saved") and success["view"] is None
    assert view.is_finished()


async def test_a_message_that_was_deleted_meanwhile_becomes_a_new_message_again(editing: _Setup) -> None:
    draft = a_stored_button(editing.session)
    editing.message.edit.side_effect = NotFound(_response(404), "Unknown Message")

    interaction, _ = await _save(editing)

    assert_back_to_sending(editing.session, draft)
    assert _error(interaction) == _tr("builder.errors.message_deleted")
    assert isinstance(shown_view(interaction), EmbedBuilderGUI) and editing.session.active_view is shown_view(interaction)
    editing.rollback.assert_awaited_once()


async def test_when_a_deleted_message_leaves_no_room_for_the_notice_it_is_sent_apart(editing: _Setup) -> None:
    editing.session.embeds[:] = [Embed(title=f"Embed {number}") for number in range(MAX_EMBED_COUNT)]
    editing.message.edit.side_effect = NotFound(_response(404), "Unknown Message")
    view, interaction = EmbedBuilderGUI(editing.session), make_interaction()

    await save_message_changes(interaction, editing.session, view)

    interaction.followup.send.assert_awaited_once_with(_tr("builder.errors.message_deleted"), ephemeral=True)
    assert len(interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]) == MAX_EMBED_COUNT


async def test_a_refusal_of_discord_is_explained_or_raised(editing: _Setup) -> None:
    refusal = HTTPException(_response(404), {"code": 10003, "message": "Unknown Channel"})
    editing.message.edit.side_effect = refusal
    interaction, _ = await _save(editing)
    assert _error(interaction) == send_problem_text(LANGUAGE, refusal)

    editing.message.edit.side_effect = HTTPException(_response(500), "boom")
    with pytest.raises(HTTPException):
        await _save(editing)


async def test_any_other_failure_takes_the_buttons_back_while_saving(editing: _Setup) -> None:
    editing.message.edit.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await _save(editing)

    editing.rollback.assert_awaited_once()

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import HTTPException, Member, Message, NotFound, TextChannel

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_MEDIA_ITEMS, MAX_V2_TOTAL_TEXT_LENGTH
from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.views import send as send_module
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.container.views.send import SendConfirmView, save_message_changes
from features.misc.builder.discord_errors import send_problem_text
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.persistence.store import Persisted
from features.misc.builder.session import WebhookSender
from features.misc.builder.validation import format_missing_permissions, get_channel_placeholder
from tests.interactive.screen_support import (
    LANGUAGE,
    click_button,
    container_session,
    make_interaction,
    shown_view,
    view_text,
)
from tests.shared_support import a_stored_button, assert_back_to_sending, fake_persistence


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _permissions(*, view_channel: bool = True, send_messages: bool = True, mention_everyone: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        view_channel=view_channel, send_messages=send_messages, mention_everyone=mention_everyone, manage_webhooks=True
    )


def _sent_message() -> SimpleNamespace:
    return SimpleNamespace(channel=SimpleNamespace(id=7), id=55, jump_url="https://discord.com/channels/1/7/55")


class _Setup(SimpleNamespace):
    """A session with a channel that records what is sent to it, and the persistence of the buttons replaced."""

    session: ContainerBuilderSession
    channel: MagicMock
    persisted: Persisted
    persist: AsyncMock
    rollback: AsyncMock
    attach: AsyncMock


@pytest.fixture
def setup(monkeypatch: pytest.MonkeyPatch) -> _Setup:
    session = container_session()
    channel = MagicMock(spec=TextChannel)
    channel.id = 7
    channel.mention = "<#7>"
    channel.send = AsyncMock(return_value=_sent_message())
    channel.guild = MagicMock()
    channel.guild.me = MagicMock(spec=Member)
    channel.permissions_for = MagicMock(return_value=_permissions())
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
    return await click_button(SendConfirmView(setup.session), ts(LANGUAGE, "buttons.confirm_yes"))


def _ref(setup: _Setup) -> str:
    return get_channel_placeholder(LANGUAGE, setup.channel, setup.channel.id)


def _place_button(session: ContainerBuilderSession, kind: DraftKind = DraftKind.BUTTON) -> None:
    draft = (
        session.library.new_draft(kind, label="Docs", url="https://example.com")
        if kind is DraftKind.LINK
        else session.library.new_draft(kind, label="Gamer")
    )
    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.ACTION_ROW, item_ids=[draft.id]))


# ------------------------------------------------------------------ the confirmation screen


def test_the_screen_says_where_the_message_goes(setup: _Setup) -> None:
    text = view_text(SendConfirmView(setup.session))

    assert ts(LANGUAGE, "info.send_confirm.title") in text and "<#7>" in text


def test_the_screen_names_the_sender_when_a_webhook_is_used(setup: _Setup) -> None:
    setup.session.webhook = WebhookSender(username="Name")
    nameless = container_session()
    nameless.webhook = WebhookSender(webhook_url="https://hook")
    nameless.slashcmd_channel = setup.channel
    nameless.slashcmd_author = setup.session.slashcmd_author

    assert ts(LANGUAGE, "info.send_confirm.webhook_notice", username="Name") in view_text(SendConfirmView(setup.session))
    assert ts(LANGUAGE, "info.send_confirm.webhook_notice", username="—") in view_text(SendConfirmView(nameless))


def test_a_message_that_pings_everyone_warns_a_person_who_may_not(setup: _Setup) -> None:
    setup.session.components[:] = [ComponentNode(id=1, kind=ComponentKind.TEXT_DISPLAY, content="Hello @everyone")]
    setup.channel.permissions_for.return_value = _permissions(mention_everyone=False)

    assert ts(LANGUAGE, "info.send_confirm.mention_permission_warning") in view_text(SendConfirmView(setup.session))

    setup.channel.permissions_for.return_value = _permissions(mention_everyone=True)
    assert ts(LANGUAGE, "info.send_confirm.mention_permission_warning") not in view_text(SendConfirmView(setup.session))


# ------------------------------------------------------------------ confirming


async def test_without_anything_to_send_the_main_screen_comes_back(setup: _Setup) -> None:
    setup.session.components.clear()

    interaction = await _confirm(setup)

    assert isinstance(shown_view(interaction), MainView)
    setup.channel.send.assert_not_awaited()


async def test_a_person_who_may_not_write_in_the_channel_cannot_send(setup: _Setup) -> None:
    setup.channel.permissions_for.side_effect = lambda member: _permissions(
        send_messages=member is not setup.session.slashcmd_author
    )

    interaction = await _confirm(setup)

    expected = ts(
        LANGUAGE,
        "errors.user_permission_missing",
        channel=_ref(setup),
        permissions=format_missing_permissions(LANGUAGE, ["send_messages"]),
    )
    assert expected in view_text(shown_view(interaction))
    setup.channel.send.assert_not_awaited()


async def test_a_bot_that_may_not_write_in_the_channel_cannot_send(setup: _Setup) -> None:
    setup.channel.permissions_for.side_effect = lambda member: _permissions(
        view_channel=member is setup.session.slashcmd_author
    )

    interaction = await _confirm(setup)

    expected = ts(
        LANGUAGE,
        "errors.bot_permission_missing",
        channel=_ref(setup),
        permissions=format_missing_permissions(LANGUAGE, ["view_channel"]),
    )
    assert expected in view_text(shown_view(interaction))


async def test_buttons_that_run_actions_cannot_be_sent_through_a_webhook(setup: _Setup) -> None:
    setup.session.webhook = WebhookSender(username="Name")
    _place_button(setup.session)

    interaction = await _confirm(setup)

    assert t(LANGUAGE, "errors.placement_webhook") in view_text(shown_view(interaction))
    setup.persist.assert_not_awaited()


async def test_a_message_that_the_buttons_make_unsendable_is_explained(
    setup: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "sendable_problem", lambda language, placed, library: "Two replies")

    interaction = await _confirm(setup)

    assert "Two replies" in view_text(shown_view(interaction))
    setup.channel.send.assert_not_awaited()


async def test_a_message_with_more_text_than_discord_takes_is_refused(setup: _Setup) -> None:
    setup.session.components[:] = [
        ComponentNode(id=1, kind=ComponentKind.TEXT_DISPLAY, content="x" * (MAX_V2_TOTAL_TEXT_LENGTH + 1))
    ]

    interaction = await _confirm(setup)

    assert t(LANGUAGE, "errors.total_text", max=MAX_V2_TOTAL_TEXT_LENGTH) in view_text(shown_view(interaction))
    setup.persist.assert_not_awaited()


def _too_many_pictures() -> list[ComponentNode]:
    """Galleries of ten pictures: one more than a message holds."""
    galleries = MAX_V2_TOTAL_MEDIA_ITEMS // MAX_V2_MEDIA_GALLERY_ITEMS + 1
    return [
        ComponentNode(
            id=number,
            kind=ComponentKind.MEDIA_GALLERY,
            gallery_items=[GalleryItem(f"https://x/{number}-{n}.png") for n in range(MAX_V2_MEDIA_GALLERY_ITEMS)],
        )
        for number in range(1, galleries + 1)
    ]


async def test_a_message_with_more_pictures_than_discord_takes_is_refused(setup: _Setup) -> None:
    setup.session.components[:] = _too_many_pictures()

    interaction = await _confirm(setup)

    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))
    setup.persist.assert_not_awaited()
    setup.channel.send.assert_not_awaited()


async def test_a_message_is_sent_to_the_channel_and_its_buttons_are_attached_to_it(setup: _Setup) -> None:
    view = SendConfirmView(setup.session)
    interaction = await click_button(view, ts(LANGUAGE, "buttons.confirm_yes"))

    setup.channel.send.assert_awaited_once()
    assert setup.channel.send.await_args_list[-1].kwargs["view"] is not None
    setup.attach.assert_awaited_once_with(setup.session.library, setup.persisted, channel_id=7, message_id=55)
    success = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
    assert "https://discord.com/channels/1/7/55" in view_text(success) and ts(LANGUAGE, "info.success.sent") in view_text(
        success
    )
    setup.rollback.assert_not_awaited()


async def test_a_message_is_sent_through_the_webhook_when_there_is_a_sender(
    setup: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.session.webhook = WebhookSender(username="Name")
    through_webhook = AsyncMock(return_value=(_sent_message(), None))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "send_via_webhook", through_webhook)

    await _confirm(setup)

    through_webhook.assert_awaited_once()
    setup.channel.send.assert_not_awaited()
    setup.attach.assert_awaited_once()


async def test_a_webhook_that_cannot_send_is_explained_and_the_buttons_are_not_kept(
    setup: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.session.webhook = WebhookSender(username="Name")
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "send_via_webhook", AsyncMock(return_value=(None, "No webhook right")))

    interaction = await _confirm(setup)

    assert "No webhook right" in view_text(shown_view(interaction))
    setup.rollback.assert_awaited_once_with(setup.session.library, setup.persisted)
    setup.attach.assert_not_awaited()


async def test_a_message_that_discord_refuses_for_a_reason_is_explained(setup: _Setup) -> None:
    refusal = HTTPException(_response(404), {"code": 10003, "message": "Unknown Channel"})
    setup.channel.send.side_effect = refusal

    interaction = await _confirm(setup)

    assert isinstance(shown_view(interaction), SendConfirmView)
    problem = send_problem_text(LANGUAGE, refusal)
    assert problem is not None and problem in view_text(shown_view(interaction))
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
    interaction = await click_button(SendConfirmView(setup.session), ts(LANGUAGE, "buttons.confirm_no"))

    assert isinstance(shown_view(interaction), MainView)


def test_the_screen_can_show_an_error(setup: _Setup) -> None:
    assert "Oops" in view_text(SendConfirmView(setup.session, error="Oops"))


# ------------------------------------------------------------------ saving changes to a message that was sent


@pytest.fixture
def editing(setup: _Setup) -> _Setup:
    message = MagicMock(spec=Message)
    message.id = 55
    message.jump_url = "https://discord.com/channels/1/7/55"
    message.channel = setup.channel
    message.edit = AsyncMock()
    setup.session.target_message = message
    setup.session.edit_mode = True
    setup.message = message
    return setup


async def _save(setup: _Setup) -> tuple[MagicMock, MainView]:
    view = MainView(setup.session)
    interaction = make_interaction()
    await save_message_changes(interaction, setup.session, view)
    return interaction, view


async def test_nothing_is_saved_without_anything_to_save(editing: _Setup) -> None:
    editing.session.components.clear()

    interaction, _ = await _save(editing)

    assert t(LANGUAGE, "errors.nothing_to_save") in view_text(shown_view(interaction))
    editing.message.edit.assert_not_awaited()


async def test_nothing_is_saved_when_the_bot_may_not_write_in_the_channel(editing: _Setup) -> None:
    editing.channel.permissions_for.return_value = _permissions(send_messages=False)

    interaction, _ = await _save(editing)

    expected = ts(
        LANGUAGE,
        "errors.bot_permission_missing",
        channel=_ref(editing),
        permissions=format_missing_permissions(LANGUAGE, ["send_messages"]),
    )
    assert expected in view_text(shown_view(interaction))


async def test_nothing_is_saved_when_the_buttons_make_the_message_unsendable(
    editing: _Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(send_module, "sendable_problem", lambda language, placed, library: "Two replies")

    interaction, _ = await _save(editing)

    assert "Two replies" in view_text(shown_view(interaction))


async def test_nothing_is_saved_when_there_is_more_text_than_discord_takes(editing: _Setup) -> None:
    editing.session.components[:] = [
        ComponentNode(id=1, kind=ComponentKind.TEXT_DISPLAY, content="x" * (MAX_V2_TOTAL_TEXT_LENGTH + 1))
    ]

    interaction, _ = await _save(editing)

    assert t(LANGUAGE, "errors.total_text", max=MAX_V2_TOTAL_TEXT_LENGTH) in view_text(shown_view(interaction))
    editing.persist.assert_not_awaited()


async def test_nothing_is_saved_when_there_are_more_pictures_than_discord_takes(editing: _Setup) -> None:
    editing.session.components[:] = _too_many_pictures()

    interaction, _ = await _save(editing)

    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))
    editing.persist.assert_not_awaited()


async def test_the_changes_are_written_to_the_message_and_the_buttons_are_attached(editing: _Setup) -> None:
    interaction, view = await _save(editing)

    editing.message.edit.assert_awaited_once()
    editing.attach.assert_awaited_once_with(editing.session.library, editing.persisted, channel_id=7, message_id=55)
    success = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
    assert ts(LANGUAGE, "info.success.saved") in view_text(success) and "https://discord.com/channels/1/7/55" in view_text(
        success
    )
    assert view.is_finished()


async def test_a_message_that_was_deleted_meanwhile_becomes_a_new_message_again(editing: _Setup) -> None:
    draft = a_stored_button(editing.session)
    editing.message.edit.side_effect = NotFound(_response(404), "Unknown Message")

    interaction, _ = await _save(editing)

    assert_back_to_sending(editing.session, draft)
    assert ts(LANGUAGE, "errors.message_deleted") in view_text(shown_view(interaction))
    editing.rollback.assert_awaited_once()


async def test_a_refusal_of_discord_is_explained_or_raised(editing: _Setup) -> None:
    editing.message.edit.side_effect = HTTPException(_response(404), {"code": 10003, "message": "Unknown Channel"})
    interaction, _ = await _save(editing)
    assert isinstance(shown_view(interaction), MainView)

    editing.message.edit.side_effect = HTTPException(_response(500), "boom")
    with pytest.raises(HTTPException):
        await _save(editing)


async def test_any_other_failure_takes_the_buttons_back_while_saving(editing: _Setup) -> None:
    editing.message.edit.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await _save(editing)

    editing.rollback.assert_awaited_once()

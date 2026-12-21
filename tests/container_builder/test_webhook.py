from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import AllowedMentions, Forbidden, HTTPException, NotFound, Webhook

from features.misc.builder.container.modals import webhook as webhook_modals
from features.misc.builder.container.modals.webhook import ChannelModal, WebhookModal
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import ts
from features.misc.builder.container.util import webhook as webhook_util
from features.misc.builder.container.util.webhook import send_via_webhook
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.container.views.webhook import WebhookConfirmView, WebhookView, apply_sender
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.media_check import MediaCheckError, MediaHead
from features.misc.builder.session import WebhookSender
from features.misc.builder.webhook import webhook_forbidden_text, webhook_invalid_text, webhook_limit_text
from tests.interactive.screen_support import (
    LANGUAGE,
    click_button,
    container_session,
    find_button,
    make_interaction,
    shown_view,
    view_text,
)
from tests.media_support import DOCUMENT
from tests.shared_support import reread


def _session() -> ContainerBuilderSession:
    session = container_session()
    session.slashcmd_channel = SimpleNamespace(  # type: ignore[assignment]
        id=7,
        mention="<#7>",
        guild=SimpleNamespace(me=SimpleNamespace(display_name="Clank")),
        permissions_for=lambda member: SimpleNamespace(manage_webhooks=True),
    )
    return session


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _sender() -> WebhookSender:
    return WebhookSender(username="Name", webhook_url="https://discord.com/api/webhooks/1/abc", display_name="Hook")


# ------------------------------------------------------------------ the modal for name, avatar and webhook


def test_the_modal_starts_with_the_sender_that_is_set() -> None:
    session = _session()
    session.webhook = WebhookSender(
        username="Name", avatar_url="https://x/a.png", webhook_url="https://hook", explicit_url=True
    )

    modal = WebhookModal(session)

    assert (modal.name_input.default, modal.avatar_input.default, modal.url_input.default) == (
        "Name",
        "https://x/a.png",
        "https://hook",
    )


def test_a_webhook_the_bot_found_itself_is_not_offered_as_an_url() -> None:
    session = _session()
    session.webhook = WebhookSender(username="Name", webhook_url="https://hook", explicit_url=False)

    assert WebhookModal(session).url_input.default is None


def _webhook_modal(session: ContainerBuilderSession, *, name: str = "", avatar: str = "", url: str = "") -> WebhookModal:
    modal = WebhookModal(session)
    modal.name_input, modal.avatar_input, modal.url_input = _answer(name), _answer(avatar), _answer(url)  # type: ignore[assignment]
    return modal


async def test_an_avatar_that_is_no_image_link_is_refused() -> None:
    session, interaction = _session(), make_interaction()

    await _webhook_modal(session, avatar="not a link").on_submit(interaction)

    assert session.webhook == WebhookSender()
    assert MediaCheckError("invalid_url").text(LANGUAGE) in view_text(shown_view(interaction))


async def test_an_avatar_that_is_a_link_to_no_picture_is_refused(media_network: AsyncMock) -> None:
    media_network.side_effect = None
    media_network.return_value = MediaHead(DOCUMENT, 64, "text/html")
    session, interaction = _session(), make_interaction()

    await _webhook_modal(session, avatar="https://example.com/page").on_submit(interaction)

    assert session.webhook == WebhookSender()
    assert MediaCheckError("not_image").text(LANGUAGE) in view_text(shown_view(interaction))
    interaction.response.defer.assert_awaited_once_with()  # (the file is looked at first: the answer may take a moment)


async def test_an_avatar_that_cannot_be_fetched_is_refused_with_the_reason(media_network: AsyncMock) -> None:
    media_network.side_effect = MediaCheckError("timeout")
    session, interaction = _session(), make_interaction()

    await _webhook_modal(session, avatar="https://example.com/a.png").on_submit(interaction)

    assert MediaCheckError("timeout").text(LANGUAGE) in view_text(shown_view(interaction))


async def test_an_avatar_that_was_set_already_is_not_looked_at_again(
    media_network: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, interaction = _session(), make_interaction()
    session.webhook = WebhookSender(username="Name", avatar_url="https://example.com/a.png")
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", AsyncMock(return_value=(_sender(), None)))

    await _webhook_modal(session, name="Other", avatar="https://example.com/a.png").on_submit(interaction)

    media_network.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()


async def test_a_sender_that_cannot_be_made_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    session, interaction = _session(), make_interaction()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", AsyncMock(return_value=(None, "No right to manage webhooks")))

    await _webhook_modal(session, name="  Name  ").on_submit(interaction)

    assert "No right to manage webhooks" in view_text(shown_view(interaction))
    assert session.webhook == WebhookSender()


async def test_a_sender_that_was_made_is_set_with_what_was_typed(monkeypatch: pytest.MonkeyPatch) -> None:
    session, interaction = _session(), make_interaction()
    resolve = AsyncMock(return_value=(_sender(), None))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", resolve)

    await _webhook_modal(session, name=" Name ", avatar="https://example.com/a.png", url=" https://hook ").on_submit(
        interaction
    )

    assert resolve.await_args_list[-1].kwargs == {
        "username": "Name",
        "avatar_url": "https://example.com/a.png",
        "webhook_url": "https://hook",
    }
    assert session.webhook == _sender() and isinstance(shown_view(interaction), WebhookView)


async def test_nothing_typed_means_no_name_and_no_avatar(monkeypatch: pytest.MonkeyPatch) -> None:
    resolve = AsyncMock(return_value=(None, "x"))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", resolve)

    await _webhook_modal(_session()).on_submit(make_interaction())

    assert (
        resolve.await_args_list[-1].kwargs["username"] is None and resolve.await_args_list[-1].kwargs["avatar_url"] is None
    )


# ------------------------------------------------------------------ the modal for the channel


async def test_without_a_chosen_channel_the_message_goes_to_where_the_command_was_started() -> None:
    session, interaction = _session(), make_interaction()
    session.channel = MagicMock()
    modal = ChannelModal(session)
    modal.channel_input = SimpleNamespace(values=[])  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert reread(session.channel) is None and isinstance(shown_view(interaction), MainView)


async def test_a_chosen_channel_is_looked_up_and_becomes_the_target(monkeypatch: pytest.MonkeyPatch) -> None:
    session, interaction = _session(), make_interaction()
    channel = MagicMock()
    resolve = AsyncMock(return_value=channel)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_selected_channel", resolve)
    modal = ChannelModal(session)
    modal.channel_input = SimpleNamespace(values=["picked"])  # type: ignore[assignment]

    await modal.on_submit(interaction)

    resolve.assert_awaited_once_with("picked")
    assert session.channel is channel


# ------------------------------------------------------------------ sending through the webhook


def _node() -> ComponentNode:
    return ComponentNode(id=1, kind=ComponentKind.TEXT_DISPLAY, content="Hello")


@pytest.fixture
def hook(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    webhook = SimpleNamespace(send=AsyncMock(return_value="sent message"))
    resolve = AsyncMock(return_value=webhook)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_util, "resolve_send_webhook", resolve)
    return SimpleNamespace(webhook=webhook, resolve=resolve)


async def _send(session: ContainerBuilderSession) -> tuple[object, str | None]:
    return await send_via_webhook(make_interaction(), session.slashcmd_channel, session, [_node()], AllowedMentions.none())


async def test_a_message_is_sent_through_the_webhook_with_the_identity_of_the_sender(hook: SimpleNamespace) -> None:
    session = _session()
    session.webhook = WebhookSender(username="Name", avatar_url="https://x/a.png")

    message, error = await _send(session)

    assert (message, error) == ("sent message", None)
    kwargs = hook.webhook.send.await_args_list[-1].kwargs
    assert kwargs["wait"] is True and kwargs["username"] == "Name" and kwargs["avatar_url"] == "https://x/a.png"
    assert kwargs["view"] is not None


async def test_a_bot_that_may_not_manage_webhooks_is_told_so(hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = Forbidden(_response(403), "Missing Permissions")

    session = _session()

    message, error = await _send(session)

    assert message is None and error == webhook_forbidden_text(session, session.slashcmd_channel)


async def test_a_channel_that_has_all_the_webhooks_it_may_is_told_so(hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = HTTPException(
        _response(400), {"code": 30007, "message": "Maximum number of webhooks reached"}
    )

    session = _session()

    message, error = await _send(session)

    assert message is None and error == webhook_limit_text(session, session.slashcmd_channel)


async def test_any_other_error_while_finding_the_webhook_is_raised(hook: SimpleNamespace) -> None:
    hook.resolve.side_effect = HTTPException(_response(500), {"code": 0, "message": "boom"})

    with pytest.raises(HTTPException):
        await _send(_session())


@pytest.mark.parametrize("status", [401, 404])
async def test_a_webhook_that_does_not_exist_any_more_is_given_up(hook: SimpleNamespace, status: int) -> None:
    session = _session()
    session.webhook = _sender()
    hook.webhook.send.side_effect = HTTPException(_response(status), "Unknown Webhook")

    message, error = await _send(session)

    assert message is None and error == webhook_invalid_text(LANGUAGE)
    assert session.webhook == WebhookSender()  # no longer treated as a configured identity


async def test_any_other_error_while_sending_is_raised(hook: SimpleNamespace) -> None:
    hook.webhook.send.side_effect = HTTPException(_response(500), "boom")

    with pytest.raises(HTTPException):
        await _send(_session())


# ------------------------------------------------------------------ the screens


async def test_a_sender_without_buttons_that_run_actions_is_set_at_once() -> None:
    session, interaction = _session(), make_interaction()

    await apply_sender(interaction, session, _sender())

    assert session.webhook == _sender() and isinstance(shown_view(interaction), WebhookView)


async def test_a_sender_that_costs_the_buttons_that_run_actions_has_to_be_confirmed() -> None:
    session, interaction = _session(), make_interaction()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")

    await apply_sender(interaction, session, _sender())

    assert session.webhook == WebhookSender() and isinstance(shown_view(interaction), WebhookConfirmView)


async def test_a_sender_that_is_none_is_set_even_with_buttons() -> None:
    session, interaction = _session(), make_interaction()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")

    await apply_sender(interaction, session, WebhookSender())

    assert isinstance(shown_view(interaction), WebhookView)


async def test_confirming_removes_the_buttons_and_sets_the_sender() -> None:
    session = _session()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    view = WebhookConfirmView(session, _sender())

    interaction = await click_button(view, ts(LANGUAGE, "buttons.confirm_yes"))

    assert session.library.interactive() == [] and session.webhook == _sender()
    assert isinstance(shown_view(interaction), WebhookView)


async def test_declining_keeps_everything_as_it_was() -> None:
    session = _session()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    view = WebhookConfirmView(session, _sender())

    interaction = await click_button(view, ts(LANGUAGE, "buttons.confirm_no"))

    assert len(session.library.interactive()) == 1 and session.webhook == WebhookSender()
    assert isinstance(shown_view(interaction), WebhookView)


def test_the_screen_names_the_sender_that_is_set_or_the_bot() -> None:
    enabled, disabled = _session(), _session()
    enabled.webhook = WebhookSender(username="Name")
    nameless = _session()
    nameless.webhook = WebhookSender(webhook_url="https://hook")

    assert "Name" in view_text(WebhookView(enabled))
    assert "Clank" in view_text(WebhookView(disabled))
    assert "—" in view_text(WebhookView(nameless))  # a webhook with no name of its own


def test_the_screen_can_show_an_error() -> None:
    assert "Oops" in view_text(WebhookView(_session(), error="Oops"))


async def test_the_back_button_leads_to_the_main_screen() -> None:
    interaction = await click_button(WebhookView(_session()), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MainView)


async def test_the_set_button_opens_the_modal() -> None:
    interaction = await click_button(WebhookView(_session()), ts(LANGUAGE, "buttons.webhook_set"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], WebhookModal)


def test_the_edit_button_takes_the_place_of_the_set_button_and_the_remove_button_works_only_with_a_sender() -> None:
    with_sender = _session()
    with_sender.webhook = WebhookSender(username="Name")

    assert click_labels(WebhookView(with_sender)) == [
        ts(LANGUAGE, "buttons.back"),
        ts(LANGUAGE, "buttons.webhook_edit"),
        ts(LANGUAGE, "buttons.webhook_remove"),
    ]
    remove = find_button(WebhookView(_session()), ts(LANGUAGE, "buttons.webhook_remove"))
    assert remove.disabled is True


def click_labels(view: object) -> list[str]:
    return [str(child.label) for child in view.walk_children() if hasattr(child, "label")]  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "error", [None, NotFound(_response(404), "gone"), Forbidden(_response(403), "no"), HTTPException(_response(500), "x")]
)
async def test_removing_the_sender_deletes_its_webhook_and_resets_it_whatever_discord_says(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    session = _session()
    session.webhook = _sender()
    deleted = AsyncMock(side_effect=error)
    monkeypatch.setattr(Webhook, "from_url", MagicMock(return_value=SimpleNamespace(delete=deleted)))

    interaction = await click_button(WebhookView(session), ts(LANGUAGE, "buttons.webhook_remove"))

    deleted.assert_awaited_once()
    assert session.webhook == WebhookSender() and isinstance(shown_view(interaction), WebhookView)


async def test_removing_a_sender_without_a_webhook_has_nothing_to_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session()
    session.webhook = WebhookSender(username="Name")
    from_url = MagicMock()
    monkeypatch.setattr(Webhook, "from_url", from_url)

    await click_button(WebhookView(session), ts(LANGUAGE, "buttons.webhook_remove"))

    from_url.assert_not_called()
    assert session.webhook == WebhookSender()

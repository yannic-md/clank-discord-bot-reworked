from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Embed, Forbidden, HTTPException, NotFound, Webhook

from core.i18n.translator import translate
from features.misc.builder.embed.modals import webhook as webhook_modals
from features.misc.builder.embed.modals.webhook import ChannelModal, WebhookModal
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.webhook import WebhookConfirmView, WebhookView, apply_sender
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.media_check import MediaCheckError, MediaHead
from features.misc.builder.session import WebhookSender
from tests.embed_builder.conftest import session_with_channel
from tests.interactive.screen_support import LANGUAGE, click_button, make_interaction, shown_view
from tests.media_support import DOCUMENT
from tests.shared_support import reread


def _tr(key: str) -> str:
    return translate(LANGUAGE, key)


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _sender() -> WebhookSender:
    return WebhookSender(username="Name", webhook_url="https://discord.com/api/webhooks/1/abc", display_name="Hook")


def _description(interaction: MagicMock, index: int = -1) -> str | None:
    return interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][index].description


# ------------------------------------------------------------------ the modal for name, avatar and webhook


def test_the_modal_starts_with_the_sender_that_is_set(session: BuilderSession) -> None:
    session.webhook = WebhookSender(
        username="Name", avatar_url="https://x/a.png", webhook_url="https://hook", explicit_url=True
    )

    modal = WebhookModal(session)

    assert (modal.name_input.default, modal.avatar_input.default, modal.url_input.default) == (
        "Name",
        "https://x/a.png",
        "https://hook",
    )


def test_a_webhook_the_bot_found_itself_is_not_offered_as_an_url(session: BuilderSession) -> None:
    session.webhook = WebhookSender(username="Name", webhook_url="https://hook", explicit_url=False)

    assert WebhookModal(session).url_input.default is None


def _webhook_modal(session: BuilderSession, *, name: str = "", avatar: str = "", url: str = "") -> WebhookModal:
    modal = WebhookModal(session)
    modal.name_input, modal.avatar_input, modal.url_input = _answer(name), _answer(avatar), _answer(url)  # type: ignore[assignment]
    return modal


async def test_an_avatar_that_is_no_image_link_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _webhook_modal(session, avatar="not a link").on_submit(interaction)

    assert session.webhook == WebhookSender()
    assert _description(interaction) == MediaCheckError("invalid_url").text(LANGUAGE)


async def test_an_avatar_that_is_a_link_to_no_picture_is_refused(session: BuilderSession, media_network: AsyncMock) -> None:
    media_network.side_effect = None
    media_network.return_value = MediaHead(DOCUMENT, 64, "text/html")
    interaction = make_interaction()

    await _webhook_modal(session, avatar="https://example.com/page").on_submit(interaction)

    assert session.webhook == WebhookSender()
    assert _description(interaction) == MediaCheckError("not_image").text(LANGUAGE)
    interaction.response.defer.assert_awaited_once_with()  # (the file is looked at first: the answer may take a moment)


async def test_an_avatar_that_cannot_be_fetched_is_refused_with_the_reason(
    session: BuilderSession, media_network: AsyncMock
) -> None:
    media_network.side_effect = MediaCheckError("not_found", status=404)
    interaction = make_interaction()

    await _webhook_modal(session, avatar="https://example.com/a.png").on_submit(interaction)

    assert _description(interaction) == MediaCheckError("not_found", status=404).text(LANGUAGE)


async def test_an_avatar_that_was_set_already_is_not_looked_at_again(
    session: BuilderSession, media_network: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.webhook = WebhookSender(username="Name", avatar_url="https://example.com/a.png")
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", AsyncMock(return_value=(_sender(), None)))
    interaction = make_interaction()

    await _webhook_modal(session, name="Other", avatar="https://example.com/a.png").on_submit(interaction)

    media_network.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()


async def test_a_sender_that_cannot_be_made_is_explained(session: BuilderSession, monkeypatch: pytest.MonkeyPatch) -> None:
    interaction = make_interaction()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", AsyncMock(return_value=(None, "No right to manage webhooks")))

    await _webhook_modal(session, name="  Name  ").on_submit(interaction)

    assert _description(interaction) == "No right to manage webhooks" and session.webhook == WebhookSender()


async def test_a_refusal_without_a_reason_is_shown_without_text(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction = make_interaction()
    interaction.response.send_message = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", AsyncMock(return_value=(None, None)))

    await _webhook_modal(session).on_submit(interaction)

    assert session.webhook == WebhookSender()


async def test_a_sender_that_was_made_is_set_with_what_was_typed(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction = make_interaction()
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


async def test_nothing_typed_means_no_name_and_no_avatar(session: BuilderSession, monkeypatch: pytest.MonkeyPatch) -> None:
    resolve = AsyncMock(return_value=(None, "x"))
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_new_sender", resolve)

    await _webhook_modal(session).on_submit(make_interaction())

    assert (
        resolve.await_args_list[-1].kwargs["username"] is None and resolve.await_args_list[-1].kwargs["avatar_url"] is None
    )


# ------------------------------------------------------------------ the modal for the channel


async def test_without_a_chosen_channel_the_message_goes_to_where_the_command_was_started(session: BuilderSession) -> None:
    interaction = make_interaction()
    session.channel = MagicMock()
    modal = ChannelModal(session)
    modal.channel_input = SimpleNamespace(values=[])  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert reread(session.channel) is None and isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_a_chosen_channel_is_looked_up_and_becomes_the_target(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    interaction = make_interaction()
    channel = SimpleNamespace(name="picked", permissions_for=lambda member: SimpleNamespace(manage_webhooks=True))
    resolve = AsyncMock(return_value=channel)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(webhook_modals, "resolve_selected_channel", resolve)
    modal = ChannelModal(session)
    modal.channel_input = SimpleNamespace(values=["picked"])  # type: ignore[assignment]

    await modal.on_submit(interaction)

    resolve.assert_awaited_once_with("picked")
    assert session.channel is channel  # type: ignore[comparison-overlap]


# ------------------------------------------------------------------ the screens


async def test_a_sender_without_buttons_that_run_actions_is_set_at_once(session: BuilderSession) -> None:
    interaction = make_interaction()

    await apply_sender(interaction, session, _sender())

    assert session.webhook == _sender() and isinstance(shown_view(interaction), WebhookView)


async def test_a_sender_that_costs_the_buttons_that_run_actions_has_to_be_confirmed(session: BuilderSession) -> None:
    interaction = make_interaction()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")

    await apply_sender(interaction, session, _sender())

    assert session.webhook == WebhookSender() and isinstance(shown_view(interaction), WebhookConfirmView)


async def test_a_sender_that_is_none_is_set_even_with_buttons(session: BuilderSession) -> None:
    interaction = make_interaction()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")

    await apply_sender(interaction, session, WebhookSender())

    assert isinstance(shown_view(interaction), WebhookView)


async def test_confirming_removes_the_buttons_and_sets_the_sender(session: BuilderSession) -> None:
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    view = WebhookConfirmView(session, _sender())

    interaction = await click_button(view, _tr("builder.buttons.confirm_yes"))

    assert session.library.interactive() == [] and session.webhook == _sender()
    assert isinstance(shown_view(interaction), WebhookView)


async def test_declining_keeps_everything_as_it_was(session: BuilderSession) -> None:
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    view = WebhookConfirmView(session, _sender())

    interaction = await click_button(view, _tr("builder.buttons.confirm_no"))

    assert len(session.library.interactive()) == 1 and session.webhook == WebhookSender()
    assert isinstance(shown_view(interaction), WebhookView)


def _description_of(view: WebhookView) -> str:
    return view.info_embed.description or ""


def test_the_screen_names_the_sender_that_is_set_or_the_bot() -> None:
    named = _with(session_with_channel(), WebhookSender(username="Name"))
    nameless = _with(session_with_channel(), WebhookSender(webhook_url="https://hook"))

    assert "Name" in _description_of(WebhookView(named))
    assert "Clank" in _description_of(WebhookView(session_with_channel()))
    assert "—" in _description_of(WebhookView(nameless))  # a webhook with no name of its own


def _with(session: BuilderSession, sender: WebhookSender) -> BuilderSession:
    session.webhook = sender
    return session


async def test_the_back_button_leads_to_the_main_screen(session: BuilderSession) -> None:
    interaction = await click_button(WebhookView(session), _tr("builder.buttons.back"))

    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_the_set_button_opens_the_modal(session: BuilderSession) -> None:
    interaction = await click_button(WebhookView(session), _tr("builder.buttons.webhook_set"))

    assert isinstance(interaction.response.send_modal.await_args_list[-1].args[0], WebhookModal)


def test_the_edit_button_takes_the_place_of_the_set_button_and_the_remove_button_works_only_with_a_sender(
    session: BuilderSession,
) -> None:
    def labels(view: WebhookView) -> dict[str, bool]:
        return {str(b.label): b.disabled for b in view.walk_children() if hasattr(b, "label")}  # type: ignore[attr-defined]

    assert labels(WebhookView(session))[_tr("builder.buttons.webhook_remove")] is True
    assert _tr("builder.buttons.webhook_set") in labels(WebhookView(session))

    with_sender = labels(WebhookView(_with(session, WebhookSender(username="Name"))))
    assert with_sender[_tr("builder.buttons.webhook_remove")] is False
    assert _tr("builder.buttons.webhook_edit") in with_sender and _tr("builder.buttons.webhook_set") not in with_sender


@pytest.mark.parametrize(
    "error", [None, NotFound(_response(404), "gone"), Forbidden(_response(403), "no"), HTTPException(_response(500), "x")]
)
async def test_removing_the_sender_deletes_its_webhook_and_resets_it_whatever_discord_says(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    session.webhook = _sender()
    deleted = AsyncMock(side_effect=error)
    monkeypatch.setattr(Webhook, "from_url", MagicMock(return_value=SimpleNamespace(delete=deleted)))

    interaction = await click_button(WebhookView(session), _tr("builder.buttons.webhook_remove"))

    deleted.assert_awaited_once()
    assert session.webhook == WebhookSender() and isinstance(shown_view(interaction), WebhookView)


async def test_removing_a_sender_without_a_webhook_has_nothing_to_delete(
    session: BuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.webhook = WebhookSender(username="Name")
    from_url = MagicMock()
    monkeypatch.setattr(Webhook, "from_url", from_url)

    await click_button(WebhookView(session), _tr("builder.buttons.webhook_remove"))

    from_url.assert_not_called()
    assert session.webhook == WebhookSender()


def test_the_confirmation_names_how_many_buttons_are_lost(session: BuilderSession) -> None:
    session.library.new_draft(DraftKind.BUTTON, label="One")
    session.library.new_draft(DraftKind.BUTTON, label="Two")

    view = WebhookConfirmView(session, _sender())

    assert isinstance(view.info_embed, Embed) and "2" in (view.info_embed.description or "")

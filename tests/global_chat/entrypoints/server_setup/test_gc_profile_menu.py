from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Colour, HTTPException, SeparatorSpacing
from discord.ui import Button, Label, Separator, TextDisplay, Thumbnail

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.stats import ServerStats, StatsService
from features.global_chat.entrypoints.commands.server_setup import profile_menu
from features.global_chat.entrypoints.commands.server_setup.admin_menu import AdminAction, AdminView, run_admin
from features.global_chat.entrypoints.commands.server_setup.profile_menu import (
    DescriptionModal,
    IdentityModal,
    ProfileView,
    webhook_avatar_url,
)
from features.global_chat.setup import profile_service
from features.global_chat.setup.chat_webhook import WEBHOOK_NAME
from features.global_chat.setup.webhook_identity import IdentityProblem, WebhookIdentity
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN
AVATAR: str = "https://cdn/webhook.png"


class Profile:
    """A server in the registry, with what the menu stores and asks Discord for faked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime: Any = make_runtime()
        patch_commands(monkeypatch, "get_runtime", lambda: self.runtime)
        patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
        self.avatar_url = AsyncMock(return_value=AVATAR)
        self.stored_avatar = AsyncMock(return_value=b"stored-picture")
        self.change_identity = AsyncMock(return_value=None)
        monkeypatch.setattr(profile_menu, "webhook_avatar_url", self.avatar_url)
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(profile_menu, "get_guild_webhook_avatar", self.stored_avatar)
        monkeypatch.setattr(profile_service, "change_identity", self.change_identity)
        for name in ("set_guild_description", "set_guild_invite_public"):
            monkeypatch.setattr(profile_service, name, AsyncMock())

    def connect(self, **fields: Any) -> None:
        connect(self.runtime, 1, 10, invite_public=fields.pop("invite_public", None))
        for name, value in fields.items():
            getattr(self.runtime.registry, f"set_{name}")(1, value)

    def counted(self, description: str | None = None, *, community: bool = False) -> None:
        stats = ServerStats(1, "Home", None, 10, 1, description, community=community)
        self.runtime.stats.get.return_value = stats

    @property
    def config(self) -> Any:
        return self.runtime.registry.get(1)

    def view(self, **options: Any) -> ProfileView:
        return ProfileView(GERMAN, self.config, avatar_url=options.pop("avatar_url", AVATAR), on_back=None, **options)


@pytest.fixture
def profile(monkeypatch: pytest.MonkeyPatch) -> Profile:
    return Profile(monkeypatch)


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.profile_menu.{key}", **variables)


def _shown(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


def _buttons(view: Any) -> list[Button[Any]]:
    return [item for item in view.walk_children() if isinstance(item, Button)]


NAME_CHANGE, NAME_RESET, DESCRIPTION_CHANGE, DESCRIPTION_DELETE = range(4)  # where `_change_reset` has which button


def _change_reset(view: Any) -> list[Button[Any]]:
    """The buttons of the webhook and of the description, as they are shown: change, reset, change, delete."""
    labels = (_text("change"), _text("reset"), _text("description.delete"))
    return [button for button in _buttons(view) if button.label in labels]


def _switch(view: Any) -> Button[Any]:
    return next(button for button in _buttons(view) if button.label in (_text("invite.on"), _text("invite.off")))


async def _press(button: Button[Any]) -> MagicMock:
    interaction = admin_interaction()
    await button.callback(interaction)
    return interaction


def _redrawn(interaction: MagicMock) -> Any:
    return last_await(interaction.edit_original_response).kwargs["view"]


def _notice(view: Any) -> tuple[str, Any]:
    box = view.children[-1]
    return box.children[0].content, box.accent_colour


#
#                                       OPENING IT
#


async def test_the_button_of_the_setup_shows_the_profile_with_a_way_back(profile: Profile) -> None:
    profile.connect()
    overview = AdminView(GERMAN, 1)
    label = translate(GERMAN, "global_chat.setup_menu.buttons.profile")

    pressed = await _press(next(button for button in _buttons(overview) if button.label == label))

    pressed.response.defer.assert_awaited_once_with()
    view = _redrawn(pressed)
    assert isinstance(view, ProfileView)
    back = _buttons(view)[-1]
    assert back.label == translate(GERMAN, "global_chat.menu.back")

    returned = await _press(back)
    assert isinstance(last_await(returned.response.edit_message).kwargs["view"], AdminView)


async def test_the_action_of_the_command_shows_the_profile_without_a_way_back(profile: Profile) -> None:
    profile.connect()
    interaction = admin_interaction()

    await run_admin(interaction, AdminAction.PROFILE)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
    profile.runtime.stats.load_description.assert_awaited_once_with(1)
    sent = last_await(interaction.followup.send).kwargs
    assert sent["ephemeral"] is True
    labels = [button.label for button in _buttons(sent["view"])]
    assert translate(GERMAN, "global_chat.menu.back") not in labels


# noinspection PyTypeChecker
async def test_the_description_of_discord_is_shown_although_the_cached_server_has_none(profile: Profile) -> None:
    profile.connect()
    guild = SimpleNamespace(
        id=1, name="Home", icon=None, member_count=3, members=[], chunked=False, description=None, features=["COMMUNITY"]
    )
    client = MagicMock()
    client.get_guild.return_value = guild
    client.fetch_guild = AsyncMock(return_value=SimpleNamespace(description="From Discord"))
    profile.runtime.stats = StatsService(client)
    profile.runtime.stats.refresh(guild)
    interaction = admin_interaction()

    await run_admin(interaction, AdminAction.PROFILE)

    view = last_await(interaction.followup.send).kwargs["view"]
    assert _text("description.shown", text="From Discord") in _shown(view)
    assert _text("description.discord") in _shown(view)


def test_the_settings_come_in_order_and_far_apart(profile: Profile) -> None:
    profile.connect()

    view = profile.view()

    lines = [(item.visible, item.spacing) for item in view.walk_children() if isinstance(item, Separator)]
    assert lines == [(True, SeparatorSpacing.large)] * 3
    shown = _shown(view)
    titles = [_text(f"{setting}.title") for setting in ("identity", "description", "invite")]
    assert all(title.startswith("### ") for title in titles[:2])  # headings, not only bold
    assert f"{titles[2]}\n-# " in shown  # the invite is a switch as those of the user settings are
    assert titles[2].startswith("**")
    assert sorted(titles, key=shown.index) == titles


async def test_a_server_that_is_not_connected_has_no_profile(profile: Profile) -> None:
    interaction = admin_interaction()

    await run_admin(interaction, AdminAction.PROFILE)

    assert last_await(interaction.response.send_message).args[0] == translate(GERMAN, "global_chat.setup.not_connected")
    profile.avatar_url.assert_not_awaited()


async def test_a_server_that_disconnects_while_the_profile_opens_is_told(profile: Profile) -> None:
    profile.connect()
    interaction = admin_interaction()
    interaction.response.defer = AsyncMock(side_effect=lambda **_: profile.runtime.registry.remove(1))

    await run_admin(interaction, AdminAction.PROFILE)

    view = last_await(interaction.followup.send).kwargs["view"]
    assert _shown(view) == translate(GERMAN, "global_chat.setup.not_connected")
    assert not _buttons(view)


# noinspection PyUnresolvedReferences
async def test_a_webhook_without_any_picture_gets_the_one_it_is_meant_to_have(monkeypatch: pytest.MonkeyPatch) -> None:
    bare, completed = MagicMock(avatar=None), MagicMock()
    completed.display_avatar.url = AVATAR
    webhook = MagicMock(fetch=AsyncMock(return_value=bare))
    complete = AsyncMock(return_value=completed)
    monkeypatch.setattr(profile_menu, "Webhook", MagicMock(partial=MagicMock(return_value=webhook)))
    monkeypatch.setattr(profile_menu, "get_guild_webhook_avatar", AsyncMock(return_value=b"own-picture"))
    monkeypatch.setattr(profile_menu, "complete_identity", complete)
    client = MagicMock()

    assert await webhook_avatar_url(client, MagicMock(webhook_name="Relay")) == AVATAR
    complete.assert_awaited_once_with(bare, WebhookIdentity("Relay", b"own-picture"), client.user)


async def test_the_picture_of_the_webhook_is_looked_up_with_its_token(monkeypatch: pytest.MonkeyPatch) -> None:
    found = MagicMock()
    found.display_avatar.url = AVATAR
    webhook = MagicMock()
    webhook.fetch = AsyncMock(return_value=found)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(profile_menu, "Webhook", MagicMock(partial=MagicMock(return_value=webhook)))

    assert await webhook_avatar_url(MagicMock(), MagicMock()) == AVATAR
    webhook.fetch.assert_awaited_once_with(prefer_auth=False)

    webhook.fetch.side_effect = HTTPException(MagicMock(status=404), "gone")
    assert await webhook_avatar_url(MagicMock(), MagicMock()) is None


#
#                                       WHAT IT SHOWS
#


def test_an_own_description_is_shown_as_the_others_see_it(profile: Profile) -> None:
    profile.connect(description="All **about** `games`")
    profile.counted("From Discord")

    view = profile.view()

    # (stars that would make it bold are replaced by ones that only look like them - as in the messages)
    assert _text("description.shown", text="All \u2217\u2217about\u2217\u2217 'games'") in _shown(view)
    assert _text("description.own") in _shown(view)
    delete = _change_reset(view)[DESCRIPTION_DELETE]
    assert not delete.disabled
    assert (delete.label, str(delete.emoji), delete.style) == (_text("description.delete"), "🗑️", ButtonStyle.danger)


def test_without_an_own_description_that_of_discord_is_shown(profile: Profile) -> None:
    profile.connect()
    profile.counted("From Discord")

    view = profile.view()

    assert _text("description.shown", text="From Discord") in _shown(view)
    assert _text("description.discord") in _shown(view)
    assert not _change_reset(view)[DESCRIPTION_DELETE].disabled  # it can be deleted as well


async def test_deleting_the_description_of_discord_leaves_none(profile: Profile) -> None:
    profile.connect()
    profile.counted("From Discord")

    pressed = await _press(_change_reset(profile.view())[DESCRIPTION_DELETE])

    assert profile.config.description == ""
    view = _redrawn(pressed)
    assert _text("description.none") in _shown(view)
    assert "From Discord" not in _shown(view)
    assert _change_reset(view)[DESCRIPTION_DELETE].disabled


def test_a_long_description_of_discord_is_shown_shortened_as_the_others_see_it(profile: Profile) -> None:
    profile.connect()
    profile.counted("x" * 300)

    view = profile.view()

    assert _text("description.shown", text="x" * 119 + "…") in _shown(view)


async def test_an_empty_window_that_was_empty_keeps_the_description_of_discord(profile: Profile) -> None:
    profile.connect()
    profile.counted("From Discord")
    modal = DescriptionModal(profile.view(), None)
    modal.text_input._value = "  "
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    assert profile.config.description is None
    view = _redrawn(interaction)
    assert _text("description.shown", text="From Discord") in _shown(view)
    assert _text("description.removed") not in _shown(view)


def test_the_window_of_a_deleted_description_starts_empty(profile: Profile) -> None:
    profile.connect()

    assert DescriptionModal(profile.view(), "").text_input.default is None


@pytest.mark.parametrize("from_discord", [None, "Join https://x.example"])
def test_without_a_description_that_can_be_shown_it_says_so(profile: Profile, from_discord: str | None) -> None:
    profile.connect()
    profile.counted(from_discord)

    assert _text("description.none") in _shown(profile.view())


def test_the_webhook_is_named_and_shown_with_its_picture(profile: Profile) -> None:
    profile.connect()

    view = profile.view()

    assert _text("identity.name", name=WEBHOOK_NAME) in _shown(view)
    assert [item.media.url for item in view.walk_children() if isinstance(item, Thumbnail)] == [AVATAR]

    profile.connect(webhook_name="Relay")
    renamed = profile.view(avatar_url=None)
    assert _text("identity.name", name="Relay") in _shown(renamed)
    assert not [item for item in renamed.walk_children() if isinstance(item, Thumbnail)]


@pytest.mark.parametrize(
    ("chosen", "community", "shown"),
    [(None, False, False), (None, True, True), (True, False, True), (False, True, False)],
)
def test_the_switch_says_whether_the_others_get_the_invite(
    profile: Profile, chosen: bool | None, community: bool, shown: bool
) -> None:
    profile.connect(invite_public=chosen)
    profile.counted(community=community)

    view = profile.view()

    switch = _switch(view)
    assert switch.label == _text("invite.on" if shown else "invite.off")
    assert switch.style is (ButtonStyle.success if shown else ButtonStyle.danger)
    assert _text("invite.shown" if shown else "invite.hidden") in _shown(view)


#
#                                       CHANGING IT
#


async def test_the_switch_turns_the_invite_around(profile: Profile) -> None:
    profile.connect()

    pressed = await _press(_switch(profile.view()))

    assert profile.config.invite_public is True
    assert _switch(_redrawn(pressed)).label == _text("invite.on")


async def test_the_window_of_the_description_starts_with_what_the_server_says(profile: Profile) -> None:
    profile.connect(description="All about games")

    pressed = await _press(_change_reset(profile.view())[DESCRIPTION_CHANGE])

    modal = last_await(pressed.response.send_modal).args[0]
    assert isinstance(modal, DescriptionModal)
    assert modal.text_input.default == "All about games"


@pytest.mark.parametrize(
    ("typed", "stored_as", "key", "colour"),
    [
        ("  All about games ", "All about games", "description.saved", Colour.green()),
        ("", "", "description.removed", Colour.green()),
        ("see example.com", "Old", "description.problems.link", Colour.orange()),
    ],
)
async def test_a_submitted_description_is_stored_or_refused(
    profile: Profile, typed: str, stored_as: str | None, key: str, colour: Colour
) -> None:
    profile.connect(description="Old")
    modal = DescriptionModal(profile.view(), "Old")
    modal.text_input._value = typed
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    interaction.response.defer.assert_awaited_once_with()
    assert profile.config.description == stored_as
    assert _notice(_redrawn(interaction)) == (_text(key), colour)


async def test_the_own_description_can_be_deleted(profile: Profile) -> None:
    profile.connect(description="Old")

    pressed = await _press(_change_reset(profile.view())[DESCRIPTION_DELETE])

    assert profile.config.description == ""
    assert _notice(_redrawn(pressed))[0] == _text("description.removed")


async def test_the_window_of_the_webhook_starts_with_its_name(profile: Profile) -> None:
    profile.connect(webhook_name="Relay")

    pressed = await _press(_change_reset(profile.view())[NAME_CHANGE])

    modal = last_await(pressed.response.send_modal).args[0]
    assert isinstance(modal, IdentityModal)
    assert (modal.name_input.default, modal.name_input.placeholder) == ("Relay", WEBHOOK_NAME)
    hints = [label.description for label in modal.children if isinstance(label, Label)]
    assert hints == [None, _text("identity.modal.picture.description")]  # the name needs no explanation


def _identity_window(profile: Profile, name: str, *uploads: Any) -> IdentityModal:
    modal = IdentityModal(profile.view(), None)
    modal.name_input._value = name
    values: list[Any] = list(uploads)
    modal.picture_input._values = values  # what Discord sends back
    return modal


@pytest.mark.parametrize(("typed", "chosen"), [("  Game   Relay ", "Game Relay"), ("", None), (WEBHOOK_NAME, None)])
async def test_a_submitted_name_keeps_the_picture_the_server_chose(profile: Profile, typed: str, chosen: str | None) -> None:
    profile.connect()
    interaction = admin_interaction()

    await _identity_window(profile, typed).on_submit(interaction)

    assert last_await(profile.change_identity).args[2] == WebhookIdentity(chosen, b"stored-picture")
    assert _notice(_redrawn(interaction)) == (_text("identity.saved"), Colour.green())
    profile.avatar_url.assert_awaited_once()


# noinspection PyUnresolvedReferences
async def test_a_submitted_picture_replaces_the_old_one(profile: Profile, monkeypatch: pytest.MonkeyPatch) -> None:
    profile.connect()
    read = AsyncMock(return_value=b"new-picture")
    monkeypatch.setattr(profile_menu, "read_avatar", read)
    upload = object()
    interaction = admin_interaction()

    await _identity_window(profile, "Relay", upload).on_submit(interaction)

    read.assert_awaited_once_with(upload)
    assert last_await(profile.change_identity).args[2] == WebhookIdentity("Relay", b"new-picture")
    profile.stored_avatar.assert_not_awaited()


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("name", "uploads", "problem"),
    [
        ("My Discord", 0, IdentityProblem.NAME_FORBIDDEN),
        ("Relay", 1, IdentityProblem.NOT_A_PICTURE),
    ],
)
async def test_a_name_or_picture_that_cannot_be_used_changes_nothing(
    profile: Profile, monkeypatch: pytest.MonkeyPatch, name: str, uploads: int, problem: IdentityProblem
) -> None:
    profile.connect()
    monkeypatch.setattr(profile_menu, "read_avatar", AsyncMock(return_value=IdentityProblem.NOT_A_PICTURE))
    interaction = admin_interaction()

    await _identity_window(profile, name, *[object()] * uploads).on_submit(interaction)

    profile.change_identity.assert_not_awaited()
    text, colour = _notice(_redrawn(interaction))
    assert (text, colour) == (_text(f"identity.problems.{problem.value}", limit=80), Colour.orange())


async def test_a_change_discord_refuses_is_told(profile: Profile) -> None:
    profile.connect()
    profile.change_identity.return_value = IdentityProblem.REFUSED

    pressed = await _press(_change_reset(profile.view())[NAME_RESET])

    assert last_await(profile.change_identity).args[2] == WebhookIdentity()
    assert _notice(_redrawn(pressed)) == (_text("identity.problems.refused"), Colour.orange())
    profile.avatar_url.assert_not_awaited()


async def test_the_webhook_can_be_given_the_identity_of_the_bot_again(profile: Profile) -> None:
    profile.connect(webhook_name="Relay")

    pressed = await _press(_change_reset(profile.view())[NAME_RESET])

    assert last_await(profile.change_identity).args[2] == WebhookIdentity()
    assert _notice(_redrawn(pressed)) == (_text("identity.removed"), Colour.green())


async def test_a_server_that_disconnected_meanwhile_is_told_instead(profile: Profile) -> None:
    profile.connect()
    view = profile.view()
    reset = _change_reset(view)[NAME_RESET]
    profile.runtime.registry.remove(1)

    pressed = await _press(reset)

    profile.change_identity.assert_not_awaited()
    assert _shown(_redrawn(pressed)) == translate(GERMAN, "global_chat.setup.not_connected")


async def test_the_windows_of_a_server_that_disconnected_meanwhile_start_empty(profile: Profile) -> None:
    profile.connect(description="Old", webhook_name="Relay")
    view = profile.view()
    change_identity, _, change_description, _ = _change_reset(view)
    profile.runtime.registry.remove(1)

    described = await _press(change_description)
    named = await _press(change_identity)

    assert last_await(described.response.send_modal).args[0].text_input.default is None
    assert last_await(named.response.send_modal).args[0].name_input.default is None

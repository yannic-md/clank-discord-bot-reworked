from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Embed, TextChannel
from discord.ui import ActionRow, Button, Label, LayoutView, TextDisplay

from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import RULES_TEMPLATE_MAX_COMPONENTS, RULES_TEMPLATE_MAX_TEXT
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.rules import rules_editor as editor_module
from features.global_chat.rules.rules import RulesProblem, rebuilt_embeds
from features.global_chat.rules.rules_editor import (
    BUILT_IN,
    RulesEmbedView,
    RulesMessageView,
    RulesModal,
    only_the_team,
    open_builder,
    rules_reply,
    set_rules,
    text,
)
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import EmbedBuilderGUI
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from tests.global_chat.command_support import patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.rules.rules_support import HOME, team_member
from tests.global_chat.runtime_support import make_runtime
from tests.interactive.screen_support import find_button

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
pytestmark = pytest.mark.usefixtures("home_server")

RULES_DATA: list[dict[str, object]] = [
    {
        "kind": "container",
        "accent_colour": 5793266,
        "spoiler": False,
        "children": [
            {"kind": "text_display", "content": "### House rules"},
            {"kind": "text_display", "content": "1. Be kind"},
        ],
    }
]
EMBED_DATA: list[dict[str, object]] = [{"title": "House rules", "description": "1. Be kind", "color": 5793266}]
INTERACTIVE_DATA: list[dict[str, object]] = [{"kind": "container", "children": [{"kind": "action_row", "items": []}]}]
TOO_LONG_DATA: list[dict[str, object]] = [
    {"kind": "container", "children": [{"kind": "text_display", "content": "x" * 2000}] * 2}
]
TOO_MANY_DATA: list[dict[str, object]] = [
    {"kind": "container", "children": [{"kind": "text_display", "content": "x"}] * RULES_TEMPLATE_MAX_COMPONENTS}
]


def _texts(view: LayoutView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


class Editing:
    """The rules editor with its surroundings: a runtime with a rules book, and interactions that record the answers."""

    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch, stored: SimpleNamespace) -> None:
        self.runtime = make_runtime()
        self.stored = stored
        monkeypatch.setattr(editor_module, "get_runtime", lambda: self.runtime)

    @staticmethod
    def interaction(member: Any = None, *, channel: Any = "channel") -> MagicMock:
        interaction = MagicMock()
        interaction.user = member or team_member()
        interaction.channel = MagicMock(spec=TextChannel) if channel == "channel" else channel
        interaction.response.edit_message = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.response.send_modal = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.delete_original_response = AsyncMock()
        interaction.original_response = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    @staticmethod
    def shown(interaction: MagicMock) -> Any:
        return last_await(interaction.response.edit_message).kwargs["view"]

    @staticmethod
    def refused(interaction: MagicMock) -> str:
        call = last_await(interaction.response.send_message)
        assert call.kwargs["ephemeral"] is True
        return str(call.args[0])

    async def replaced(
        self, language: SupportedLanguage, *, kind: RulesKind = RulesKind.CONTAINER, content: str = ""
    ) -> None:
        data = RULES_DATA if kind is RulesKind.CONTAINER else EMBED_DATA
        await self.runtime.rules.replace(
            language, kind=kind, content=content, components=data, set_by=99, require_reacceptance=False
        )
        self.stored.save_rules.reset_mock()

    async def submit(
        self,
        modal: RulesModal,
        *,
        language: SupportedLanguage = ENGLISH,
        how: str = "container",
        reaccept: bool = False,
        member: Any = None,
        channel: Any = "channel",
    ) -> MagicMock:
        """Fill the window in and send it."""
        modal.language_input._values = [language.value]
        modal.how_input._value = how
        modal.reaccept_input._value = "yes" if reaccept else "no"
        interaction = self.interaction(member, channel=channel)
        if await modal.interaction_check(interaction):
            await modal.on_submit(interaction)
        return interaction

    async def opened(self, how: str, *, reaccept: bool = False) -> Any:
        """The screen of the builder the window opened."""
        interaction = await self.submit(RulesModal(ENGLISH), how=how, reaccept=reaccept)
        return last_await(interaction.response.send_message).kwargs["view"]


@pytest.fixture
def editing(monkeypatch: pytest.MonkeyPatch, stored: SimpleNamespace) -> Editing:
    return Editing(monkeypatch, stored)


#
#                                       THE BUTTON AND THE WINDOW
#


async def test_only_the_team_may_use_the_rules_editor_and_everybody_else_is_told(editing: Editing) -> None:
    allowed, stranger = editing.interaction(), editing.interaction(team_member(guild_id=1))

    assert await only_the_team(allowed, ENGLISH) is True
    assert await only_the_team(stranger, ENGLISH) is False
    assert await only_the_team(editing.interaction(MagicMock()), ENGLISH) is False  # not a member of a server

    assert editing.refused(stranger) == text(ENGLISH, "no_permission")
    allowed.response.send_message.assert_not_awaited()


async def test_the_rules_are_shown_to_everybody_and_the_team_gets_a_button(editing: Editing) -> None:
    plain = RulesMessageView(editing.runtime.rules, ENGLISH)
    team = RulesMessageView(editing.runtime.rules, ENGLISH, editable=True)

    assert plain.timeout is None
    assert not any(isinstance(child, ActionRow) for child in plain.children)
    assert _texts(team) == _texts(plain)  # the button is all the team gets: no text of its own in the message
    assert find_button(team, "Edit rules").emoji.name == "✏️"  # type: ignore[union-attr]
    assert team.timeout is not None


async def test_the_rules_can_be_shown_in_another_language_than_the_one_the_view_speaks(editing: Editing) -> None:
    await editing.replaced(GERMAN)

    view = RulesMessageView(editing.runtime.rules, ENGLISH, rules_language=GERMAN)

    assert "### House rules" in _texts(view)


async def test_the_button_of_the_team_is_checked_again_when_it_is_pressed(editing: Editing) -> None:
    view = RulesMessageView(editing.runtime.rules, ENGLISH, editable=True)

    assert await view.interaction_check(editing.interaction()) is True
    assert await view.interaction_check(editing.interaction(team_member(guild_id=1))) is False
    assert await view.interaction_check(editing.interaction(team_member(administrator=False))) is False


async def test_the_button_opens_the_window(editing: Editing) -> None:
    interaction = editing.interaction()
    view = RulesMessageView(editing.runtime.rules, GERMAN, editable=True)

    await find_button(view, "Regeln bearbeiten").callback(interaction)

    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, RulesModal)
    assert modal.title == "Regeln bearbeiten"


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
@pytest.mark.usefixtures("editing")
async def test_the_window_starts_with_the_language_of_the_server_and_without_a_new_acceptance(
    language: SupportedLanguage,
) -> None:
    modal = RulesModal(language)

    assert [(option.value, option.default) for option in modal.language_input.options] == [
        (member.value, member is language) for member in SupportedLanguage
    ]
    assert [(option.value, option.default) for option in modal.reaccept_input.options] == [("no", True), ("yes", False)]
    assert [(option.value, option.default) for option in modal.how_input.options] == [
        ("container", True),
        ("embed", False),
        (BUILT_IN, False),
    ]


async def test_the_window_offers_the_builder_the_rules_were_made_with_before(editing: Editing) -> None:
    await editing.replaced(ENGLISH, kind=RulesKind.EMBED)

    assert [option.default for option in RulesModal(ENGLISH).how_input.options] == [False, True, False]
    assert [option.default for option in RulesModal(GERMAN).how_input.options] == [True, False, False]


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
@pytest.mark.usefixtures("editing")
async def test_everything_in_the_window_fits_what_discord_allows(language: SupportedLanguage) -> None:
    modal = RulesModal(language)

    assert len(modal.title or "") <= 45
    assert len(modal.children) <= 5
    for label in modal.children:
        assert isinstance(label, Label)
        assert len(label.text) <= 45
        assert len(label.description or "") <= 100
        for option in getattr(label.component, "options", []):
            assert len(option.label) <= 100
            assert len(getattr(option, "description", None) or "") <= 100


async def test_the_window_is_checked_for_the_team_again_when_it_is_sent_in(editing: Editing) -> None:
    modal = RulesModal(ENGLISH)

    stranger = await editing.submit(modal, member=team_member(guild_id=1))
    no_admin = await editing.submit(modal, member=team_member(administrator=False))

    assert editing.refused(stranger) == text(ENGLISH, "no_permission")
    assert editing.refused(no_admin) == text(ENGLISH, "no_permission")
    stranger.response.send_message.assert_awaited_once()


#
#                                       THE BUILT-IN TEXT
#


async def test_the_built_in_text_can_be_brought_back_in_a_message_of_its_own(editing: Editing) -> None:
    await editing.replaced(ENGLISH)

    interaction = await editing.submit(RulesModal(ENGLISH), how=BUILT_IN, reaccept=True)

    editing.stored.delete_rules.assert_awaited_once()
    assert editing.runtime.rules.replaced(ENGLISH) is None
    call = last_await(interaction.response.send_message)
    assert call.kwargs["ephemeral"] is True
    interaction.response.edit_message.assert_not_awaited()  # (the message the window came from may be one of embeds)
    shown = call.kwargs["view"]
    assert _texts(shown) == _texts(RulesMessageView(editing.runtime.rules, ENGLISH))  # the built-in rules, nothing besides
    assert translate(ENGLISH, "global_chat.rules.title") in _texts(shown)[0]
    assert find_button(shown, "Edit rules").label == "Edit rules"
    editing.stored.add_to_counter.assert_awaited_once()


async def test_the_built_in_text_of_another_language_is_brought_back_without_a_new_acceptance(editing: Editing) -> None:
    await editing.replaced(GERMAN, kind=RulesKind.EMBED)

    interaction = await editing.submit(RulesModal(ENGLISH), language=GERMAN, how=BUILT_IN)

    shown = last_await(interaction.response.send_message).kwargs["view"]  # (from embeds to Components V2)
    assert translate(GERMAN, "global_chat.rules.title") in _texts(shown)[0]  # the language that was reset
    editing.stored.add_to_counter.assert_not_awaited()


#
#                                       THE MESSAGE THAT SHOWS THE RULES
#


async def test_rules_of_a_container_and_the_built_in_text_are_shown_with_components(editing: Editing) -> None:
    await editing.replaced(GERMAN)

    built_in = rules_reply(editing.runtime.rules, ENGLISH, editable=True)
    container = rules_reply(editing.runtime.rules, ENGLISH, editable=True, rules_language=GERMAN)

    assert list(built_in) == list(container) == ["view"]
    assert isinstance(container["view"], RulesMessageView)
    assert "### House rules" in _texts(container["view"])
    assert translate(ENGLISH, "global_chat.rules.title") in _texts(built_in["view"])[0]


async def test_rules_of_the_embed_builder_are_shown_as_the_embeds_they_are(editing: Editing) -> None:
    await editing.replaced(ENGLISH, kind=RulesKind.EMBED)

    reply = rules_reply(editing.runtime.rules, GERMAN, rules_language=ENGLISH)

    assert list(reply) == ["embeds"]  # no text above them, and nothing to press for everybody else
    assert [(embed.title, embed.description) for embed in reply["embeds"]] == [("House rules", "1. Be kind")]
    assert all(isinstance(embed, Embed) for embed in reply["embeds"])


async def test_the_text_of_a_message_of_embeds_stays_above_them_and_the_team_gets_the_button(editing: Editing) -> None:
    await editing.replaced(ENGLISH, kind=RulesKind.EMBED, content="Read this")

    reply = rules_reply(editing.runtime.rules, ENGLISH, editable=True)

    assert reply["content"] == "Read this"
    view = reply["view"]
    assert isinstance(view, RulesEmbedView)
    assert view.timeout is not None
    assert [button.label for button in view.children if isinstance(button, Button)] == ["Edit rules"]


async def test_the_button_under_embed_rules_is_for_the_team_and_opens_the_window(editing: Editing) -> None:
    view = RulesEmbedView(GERMAN)

    assert await view.interaction_check(editing.interaction()) is True
    stranger = editing.interaction(team_member(guild_id=1))
    assert await view.interaction_check(stranger) is False
    assert editing.refused(stranger) == text(GERMAN, "no_permission")

    interaction = editing.interaction()
    await find_button(view, "Regeln bearbeiten").callback(interaction)
    modal = last_await(interaction.response.send_modal).args[0]
    assert isinstance(modal, RulesModal) and modal.title == "Regeln bearbeiten"


#
#                                       OPENING THE BUILDERS
#


async def test_the_container_builder_opens_in_a_message_of_its_own_ready_to_hand_the_rules_over(editing: Editing) -> None:
    interaction = await editing.submit(RulesModal(GERMAN), language=GERMAN, how="container")

    call = last_await(interaction.response.send_message)
    view = call.kwargs["view"]
    assert call.kwargs["ephemeral"] is True
    assert isinstance(view, MainView)
    session = view.session
    assert isinstance(session, ContainerBuilderSession)
    assert session.hand_over is not None
    assert (session.hand_over.label, session.hand_over.back_label) == ("Festlegen", "Zurück")
    assert (session.guild_id, session.slashcmd_author_id, session.language) == (HOME, 5, GERMAN)
    assert [button.label for button in view.walk_children() if isinstance(button, Button)][:2] == ["Zurück", "Festlegen"]


async def test_the_container_builder_starts_with_the_rules_the_language_has_when_they_were_made_with_it(
    editing: Editing,
) -> None:
    await editing.replaced(GERMAN)

    interaction = await editing.submit(RulesModal(ENGLISH), language=GERMAN, how="container")

    session = last_await(interaction.response.send_message).kwargs["view"].session
    assert [node.kind.value for node in session.components] == ["container"]
    assert [child.content for child in session.components[0].children] == ["### House rules", "1. Be kind"]


async def test_the_container_builder_starts_with_a_new_text_when_the_rules_were_made_with_embeds(editing: Editing) -> None:
    await editing.replaced(ENGLISH, kind=RulesKind.EMBED)

    view = await editing.opened("container")

    assert [node.kind.value for node in view.session.components] == ["text_display"]  # what every new message starts with


async def test_the_container_builder_starts_with_a_new_text_when_the_old_rules_cannot_be_rebuilt(editing: Editing) -> None:
    unreadable: list[dict[str, object]] = [{"kind": "bogus"}]
    await editing.runtime.rules.replace(
        ENGLISH, kind=RulesKind.CONTAINER, content="", components=unreadable, set_by=1, require_reacceptance=False
    )

    view = await editing.opened("container")

    assert [node.kind.value for node in view.session.components] == ["text_display"]


async def test_the_embed_builder_opens_in_a_message_of_its_own_with_the_text_every_new_embed_message_starts_with(
    editing: Editing,
) -> None:
    interaction = await editing.submit(RulesModal(ENGLISH), how="embed")

    call = last_await(interaction.response.send_message)
    view = call.kwargs["view"]
    assert isinstance(view, EmbedBuilderGUI)
    assert call.kwargs["ephemeral"] is True
    session = view.session
    assert isinstance(session, BuilderSession)
    assert session.hand_over is not None
    assert (session.hand_over.label, session.hand_over.back_label) == ("Set", "Back")
    assert session.content == call.kwargs["content"] == translate(ENGLISH, "builder.embed.main.default_content")
    assert session.embeds == []
    labels = [button.label for button in view.children if isinstance(button, Button)]
    assert labels == ["Back", "Set", translate(ENGLISH, "builder.buttons.templates")]


async def test_the_embed_builder_starts_with_the_rules_the_language_has_when_they_were_made_with_it(
    editing: Editing,
) -> None:
    await editing.replaced(GERMAN, kind=RulesKind.EMBED, content="Read this")

    interaction = await editing.submit(RulesModal(ENGLISH), language=GERMAN, how="embed")

    session = last_await(interaction.response.send_message).kwargs["view"].session
    assert session.content == "Read this"
    assert [embed.title for embed in session.embeds] == ["House rules"]


def test_embeds_that_cannot_be_rebuilt_are_left_out_when_the_builder_starts() -> None:
    stored: list[dict[str, object]] = [{"author": "not a dict"}, {"title": "fine"}]

    assert [embed.title for embed in rebuilt_embeds(stored)] == ["fine"]


async def test_a_builder_is_not_opened_outside_of_a_server_channel(editing: Editing) -> None:
    interaction = await editing.submit(RulesModal(ENGLISH), how="embed", channel=None)

    assert editing.refused(interaction) == text(ENGLISH, "no_permission")

    direct = editing.interaction(MagicMock())  # (not a member of a server either)
    await open_builder(direct, ENGLISH, ENGLISH, RulesKind.CONTAINER, reaccept=False)
    assert editing.refused(direct) == text(ENGLISH, "no_permission")


#
#                                       SETTING THE RULES
#


def _payload(kind: PayloadKind, data: list[dict[str, object]], content: str = "") -> MessagePayload:
    return MessagePayload(content, kind, None, data)


async def test_what_the_container_builder_hands_over_becomes_the_rules_of_the_language(editing: Editing) -> None:
    interaction = editing.interaction()

    problem = await set_rules(interaction, ENGLISH, GERMAN, _payload(PayloadKind.CONTAINER, RULES_DATA), reaccept=False)

    assert problem is None
    saved = last_await(editing.stored.save_rules).args[0]
    assert (saved.language, saved.kind, saved.content, saved.components, saved.set_by) == (
        GERMAN,
        RulesKind.CONTAINER,
        "",
        RULES_DATA,
        5,
    )
    editing.stored.add_to_counter.assert_not_awaited()


async def test_what_the_embed_builder_hands_over_becomes_the_rules_of_the_language(editing: Editing) -> None:
    interaction = editing.interaction()
    payload = _payload(PayloadKind.EMBED, EMBED_DATA, "Read this")

    problem = await set_rules(interaction, ENGLISH, ENGLISH, payload, reaccept=False)

    assert problem is None
    saved = last_await(editing.stored.save_rules).args[0]
    assert (saved.kind, saved.content, saved.components) == (RulesKind.EMBED, "Read this", EMBED_DATA)


async def test_the_builder_message_goes_and_the_rules_that_were_set_are_shown_in_a_new_one_and_nothing_besides(
    editing: Editing,
) -> None:
    interaction = editing.interaction()

    await set_rules(interaction, ENGLISH, GERMAN, _payload(PayloadKind.CONTAINER, RULES_DATA), reaccept=False)

    interaction.response.defer.assert_awaited_once()
    interaction.delete_original_response.assert_awaited_once()
    call = last_await(interaction.followup.send)
    assert call.kwargs["ephemeral"] is True
    view = call.kwargs["view"]
    assert isinstance(view, RulesMessageView)
    assert _texts(view) == ["### House rules", "1. Be kind"]  # the rules that were set - no text about it
    assert find_button(view, "Edit rules").label == "Edit rules"  # the next language can be done right away


async def test_the_rules_of_the_language_that_was_set_are_shown_whatever_language_the_window_speaks(
    editing: Editing,
) -> None:
    interaction = editing.interaction()

    await set_rules(interaction, ENGLISH, GERMAN, _payload(PayloadKind.EMBED, EMBED_DATA), reaccept=False)

    call = last_await(interaction.followup.send)
    assert call.kwargs["ephemeral"] is True
    assert [embed.title for embed in call.kwargs["embeds"]] == ["House rules"]  # the embed, as an embed
    assert "content" not in call.kwargs
    assert isinstance(call.kwargs["view"], RulesEmbedView)


async def test_a_new_acceptance_is_asked_for_when_the_window_said_so(editing: Editing) -> None:
    interaction = editing.interaction()

    await set_rules(interaction, ENGLISH, ENGLISH, _payload(PayloadKind.CONTAINER, RULES_DATA), reaccept=True)

    editing.stored.add_to_counter.assert_awaited_once_with("rules_revision", 1)


async def test_somebody_who_is_not_in_the_team_any_more_cannot_set_the_rules_and_is_told_in_the_builder(
    editing: Editing,
) -> None:
    interaction = editing.interaction(team_member(administrator=False))

    problem = await set_rules(interaction, ENGLISH, ENGLISH, _payload(PayloadKind.CONTAINER, RULES_DATA), reaccept=False)

    assert problem == text(ENGLISH, "no_permission")
    editing.stored.save_rules.assert_not_awaited()
    interaction.delete_original_response.assert_not_awaited()


@pytest.mark.parametrize(
    ("kind", "data", "content", "problem"),
    [
        (PayloadKind.CONTAINER, [], "", RulesProblem.EMPTY),
        (PayloadKind.EMBED, [], "  ", RulesProblem.EMPTY),
        (PayloadKind.CONTAINER, INTERACTIVE_DATA, "", RulesProblem.INTERACTIVE),
    ],
)
async def test_rules_that_cannot_be_the_rules_are_refused_with_the_reason(
    editing: Editing, kind: PayloadKind, data: list[dict[str, object]], content: str, problem: RulesProblem
) -> None:
    interaction = editing.interaction()

    result = await set_rules(interaction, ENGLISH, ENGLISH, _payload(kind, data, content), reaccept=False)

    assert result == text(ENGLISH, f"problem.{problem.value}", limit=0)
    editing.stored.save_rules.assert_not_awaited()
    interaction.followup.send.assert_not_awaited()


@pytest.mark.parametrize(
    ("kind", "data", "problem", "limit"),
    [
        (PayloadKind.CONTAINER, TOO_LONG_DATA, RulesProblem.TOO_LONG, RULES_TEMPLATE_MAX_TEXT),
        (PayloadKind.CONTAINER, TOO_MANY_DATA, RulesProblem.TOO_MANY, RULES_TEMPLATE_MAX_COMPONENTS),
        (PayloadKind.EMBED, [{"description": "x" * 3000}], RulesProblem.TOO_LONG, RULES_TEMPLATE_MAX_TEXT),
    ],
)
async def test_rules_that_are_too_big_name_the_limit(
    editing: Editing, kind: PayloadKind, data: list[dict[str, object]], problem: RulesProblem, limit: int
) -> None:
    result = await set_rules(editing.interaction(), ENGLISH, ENGLISH, _payload(kind, data), reaccept=False)

    assert result == text(ENGLISH, f"problem.{problem.value}", limit=limit)


#
#                                       THE REAL BUILDERS, FROM THE WINDOW TO THE RULES
#


async def test_the_set_button_of_the_container_builder_sets_the_rules(editing: Editing) -> None:
    view = await editing.opened("container", reaccept=True)

    setting = editing.interaction()
    await find_button(view, "Set").callback(setting)

    saved = last_await(editing.stored.save_rules).args[0]
    assert (saved.kind, saved.language) == (RulesKind.CONTAINER, ENGLISH)
    assert saved.components[0]["kind"] == "text_display"  # the one text every new message starts with
    editing.stored.add_to_counter.assert_awaited_once()
    setting.delete_original_response.assert_awaited_once()
    assert view.is_finished()


async def test_the_back_button_of_the_container_builder_leaves_without_changing_anything(editing: Editing) -> None:
    view = await editing.opened("container")

    leaving = editing.interaction()
    await find_button(view, "Back").callback(leaving)

    leaving.response.defer.assert_awaited_once()
    leaving.delete_original_response.assert_awaited_once()
    assert view.is_finished()
    editing.stored.save_rules.assert_not_awaited()


async def test_the_container_builder_stays_open_with_the_reason_when_the_rules_cannot_be_set(editing: Editing) -> None:
    view = await editing.opened("container")
    view.session.components.clear()  # nothing left to set

    interaction = editing.interaction()
    await find_button(view, "Set").callback(interaction)

    shown = editing.shown(interaction)
    assert text(ENGLISH, "problem.empty", limit=0) in _texts(shown)
    assert not shown.is_finished()
    editing.stored.save_rules.assert_not_awaited()


async def test_the_set_button_of_the_embed_builder_sets_the_rules(editing: Editing) -> None:
    view = await editing.opened("embed")

    setting = editing.interaction()
    await find_button(view, "Set").callback(setting)

    saved = last_await(editing.stored.save_rules).args[0]
    assert (saved.kind, saved.components) == (RulesKind.EMBED, [])  # only the text of the message, no embed yet
    assert saved.content == translate(ENGLISH, "builder.embed.main.default_content")
    setting.delete_original_response.assert_awaited_once()
    assert view.is_finished()


async def test_the_back_button_of_the_embed_builder_leaves_without_changing_anything(editing: Editing) -> None:
    view = await editing.opened("embed")

    leaving = editing.interaction()
    await find_button(view, "Back").callback(leaving)

    leaving.delete_original_response.assert_awaited_once()
    assert view.is_finished()
    editing.stored.save_rules.assert_not_awaited()


async def test_the_embed_builder_stays_open_with_the_reason_when_the_rules_cannot_be_set(editing: Editing) -> None:
    view = await editing.opened("embed")
    view.session.content = ""  # no text and no embed

    interaction = editing.interaction()
    await find_button(view, "Set").callback(interaction)

    sent = last_await(interaction.response.edit_message).kwargs["embeds"]
    assert sent[-1].description == text(ENGLISH, "problem.empty", limit=0)
    assert not view.is_finished()
    editing.stored.save_rules.assert_not_awaited()


#
#                                       THE RULES COMMAND
#


# noinspection PyUnresolvedReferences
async def test_the_rules_command_gives_the_team_the_button_and_everybody_else_the_plain_rules(
    editing: Editing, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_commands(monkeypatch, "get_runtime", lambda: editing.runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=ENGLISH))
    cog = GlobalChatCommands(MagicMock())

    team, stranger, outside = (
        editing.interaction(),
        editing.interaction(team_member(guild_id=1)),
        editing.interaction(MagicMock()),
    )
    for interaction in (team, stranger, outside):
        await GlobalChatCommands.show_rules.callback(cog, interaction)  # type: ignore[call-arg, arg-type]

    views = [last_await(i.response.send_message).kwargs["view"] for i in (team, stranger, outside)]
    assert [any(isinstance(child, ActionRow) for child in view.children) for view in views] == [True, False, False]
    assert all(last_await(i.response.send_message).kwargs["ephemeral"] is True for i in (team, stranger, outside))


# noinspection PyUnresolvedReferences
async def test_the_rules_command_shows_rules_made_with_embeds_as_embeds(
    editing: Editing, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch_commands(monkeypatch, "get_runtime", lambda: editing.runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=ENGLISH))
    await editing.replaced(ENGLISH, kind=RulesKind.EMBED, content="Read this")
    cog = GlobalChatCommands(MagicMock())

    team, stranger = editing.interaction(), editing.interaction(team_member(guild_id=1))
    for interaction in (team, stranger):
        await GlobalChatCommands.show_rules.callback(cog, interaction)  # type: ignore[call-arg, arg-type]

    sent = [last_await(i.response.send_message).kwargs for i in (team, stranger)]
    assert all(kwargs["ephemeral"] is True and kwargs["content"] == "Read this" for kwargs in sent)
    assert all([embed.title for embed in kwargs["embeds"]] == ["House rules"] for kwargs in sent)
    assert isinstance(sent[0]["view"], RulesEmbedView) and "view" not in sent[1]  # only the team gets the button

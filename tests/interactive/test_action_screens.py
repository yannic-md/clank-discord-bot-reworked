from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, Role

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.interactive.editor import action_screens
from features.misc.builder.interactive.editor.action_screens import (
    MESSAGE_TYPES,
    ROLE_TYPES,
    adding_problem,
    channel_select,
    chosen_role_problem,
    message_sections,
    role_sections,
    role_select,
    save_action,
    screen_texts,
    type_options,
    with_channel,
    with_payload,
    with_roles,
    with_type,
)
from features.misc.builder.interactive.editor.describe import (
    ACTION_GROUPS,
    action_group_options,
)
from features.misc.builder.interactive.editor.modals import MessageContentModal
from features.misc.builder.interactive.models import (
    MAX_ACTIONS_PER_ITEM,
    Action,
    ActionType,
    ItemConfig,
    MessagePayload,
    PayloadKind,
)
from features.misc.builder.interactive.outgoing.templates import TemplateChoice, TemplateChoices
from features.misc.builder.interactive.roles import RoleProblem

LANGUAGE = SupportedLanguage.ENGLISH


# ------------------------------------------------------------------ the working copy of an action


def test_an_action_keeps_what_its_new_type_can_use() -> None:
    roles = Action(ActionType.ROLE_SET, roles=(1, 2))
    assert with_type(roles, ActionType.ROLE_ADD) == Action(ActionType.ROLE_ADD, roles=(1, 2))
    assert with_type(Action(ActionType.ROLE_ADD, roles=(1,)), ActionType.ROLE_SET) == Action(ActionType.ROLE_SET, roles=(1,))

    channel = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)
    assert with_type(channel, ActionType.REPLY) == Action(ActionType.REPLY, payload=MessagePayload("hi"))
    assert with_type(channel, ActionType.DM_USER).channel_id is None
    assert with_type(Action(ActionType.REPLY, payload=MessagePayload("hi")), ActionType.SEND_CHANNEL).payload is not None


def test_the_chosen_roles_are_taken_over_once_each() -> None:
    action = Action(ActionType.ROLE_SET)

    chosen = with_roles(action, [1, 2, 2])

    assert chosen.roles == (1, 2) and action.roles == ()
    assert with_roles(chosen, [9]).roles == (9,)


def test_the_message_and_the_channel_are_set_on_a_copy() -> None:
    action = Action(ActionType.SEND_CHANNEL)

    assert with_payload(action, MessagePayload("hi")).payload == MessagePayload("hi")
    assert with_channel(action, 4).channel_id == 4 and action.channel_id is None


def test_the_type_dropdown_names_each_type_and_marks_the_current_one() -> None:
    options = type_options(LANGUAGE, ROLE_TYPES, ActionType.ROLE_TOGGLE)

    assert [option.value for option in options] == [action_type.value for action_type in ROLE_TYPES]
    assert [option.label for option in options] == [
        "Add roles",
        "Remove roles",
        "Toggle roles",
        "Set roles",
    ]  # no role chosen yet: several
    assert [option.default for option in options] == [False, False, True, False]
    assert [option.value for option in type_options(LANGUAGE, MESSAGE_TYPES, ActionType.REPLY)] == [
        "reply",
        "dm_user",
        "send_channel",
    ]


def test_the_add_dropdown_offers_roles_message_delete_and_form() -> None:
    options = action_group_options(LANGUAGE)

    assert [option.value for option in options] == list(ACTION_GROUPS)
    assert [option.label for option in options] == ["Server roles", "Messages", "Delete message", "Open form"]
    assert [option.value for option in action_group_options(LANGUAGE, exclude={"open_form"})] == [
        "roles",
        "message",
        "delete_message",
    ]


# ------------------------------------------------------------------ saving


def test_a_new_action_is_added_and_a_changed_one_replaces_the_old() -> None:
    config = ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(1,))])

    assert save_action(LANGUAGE, config, [], None, Action(ActionType.ROLE_REMOVE, roles=(2,)), in_form=False) is None
    assert [action.type for action in config.actions] == [ActionType.ROLE_ADD, ActionType.ROLE_REMOVE]

    assert save_action(LANGUAGE, config, [], 0, Action(ActionType.ROLE_TOGGLE, roles=(3,)), in_form=False) is None
    assert config.actions[0] == Action(ActionType.ROLE_TOGGLE, roles=(3,)) and len(config.actions) == 2


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        (Action(ActionType.ROLE_ADD), "Roles Missing"),
        (Action(ActionType.ROLE_SET), "Roles Missing"),
        (Action(ActionType.REPLY), "Message Missing"),
        (Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi")), "Channel Missing"),
    ],
)
def test_an_incomplete_action_is_not_saved(action: Action, expected: str) -> None:
    config = ItemConfig()

    problem = save_action(LANGUAGE, config, [], None, action, in_form=False)

    assert problem is not None and expected in problem and config.actions == []


def test_an_action_that_breaks_a_rule_of_the_item_is_not_saved() -> None:
    replying = ItemConfig(actions=[Action(ActionType.REPLY, payload=MessagePayload("a"))])
    problem = save_action(LANGUAGE, replying, [], None, Action(ActionType.REPLY, payload=MessagePayload("b")), in_form=False)
    assert problem is not None and "Too Many Replies" in problem and len(replying.actions) == 1

    full = ItemConfig()
    full.actions.extend(Action(ActionType.ROLE_ADD, roles=(number,)) for number in range(MAX_ACTIONS_PER_ITEM))
    problem = save_action(LANGUAGE, full, [], None, Action(ActionType.ROLE_ADD, roles=(99,)), in_form=False)
    assert problem is not None and "Too Many Actions" in problem and len(full.actions) == MAX_ACTIONS_PER_ITEM


def test_adding_is_refused_when_the_item_is_full_or_opens_a_form() -> None:
    assert adding_problem(LANGUAGE, ItemConfig()) is None

    full = ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(n,)) for n in range(MAX_ACTIONS_PER_ITEM)])
    assert "Too Many Actions" in (adding_problem(LANGUAGE, full) or "")

    opens = ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=1)])
    assert "Only the Form" in (adding_problem(LANGUAGE, opens) or "")


def test_a_role_the_user_may_not_hand_out_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    roles = [MagicMock(spec=Role, id=1), MagicMock(spec=Role, id=2)]
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(
        action_screens, "role_problem", lambda role, creator, bot: RoleProblem.ABOVE_CREATOR if role.id == 2 else None
    )
    guild = MagicMock()

    problem = chosen_role_problem(LANGUAGE, roles, MagicMock(spec=Member), guild)

    assert problem is not None and "<@&2>" in problem
    assert chosen_role_problem(LANGUAGE, roles[:1], MagicMock(spec=Member), guild) is None


# ------------------------------------------------------------------ what the screens show


def test_the_summary_of_a_role_action_has_its_type_and_its_roles() -> None:
    plain = role_sections(LANGUAGE, Action(ActionType.ROLE_ADD, roles=(1, 2)))
    setting = role_sections(LANGUAGE, Action(ActionType.ROLE_SET, roles=(1, 3)))

    assert [section.name for section in plain] == ["Type", "Roles"]
    assert plain[0].lines == ["`ADD ROLES`"] and plain[1].lines == ["<@&1>, <@&2>"]  # capitals in a code span
    assert [section.name for section in setting] == ["Type", "Roles"]  # no group
    assert plain[0].spaced is False and plain[1].spaced is True  # a blank line between the two
    assert role_sections(LANGUAGE, Action(ActionType.ROLE_ADD))[1].lines == ["No roles set.. 😭"]


def test_the_summary_of_a_message_action_has_a_channel_only_for_a_channel_message() -> None:
    reply = message_sections(LANGUAGE, Action(ActionType.REPLY, payload=MessagePayload("Welcome!")))
    channel = message_sections(LANGUAGE, Action(ActionType.SEND_CHANNEL, channel_id=7))

    assert [section.name for section in reply] == ["Type", "Message content"] and "Welcome!" in reply[1].lines[0]
    assert [section.name for section in channel] == ["Type", "Message content", "Channel"]
    assert channel[2].lines == ["<#7>"]
    assert "pick it" in message_sections(LANGUAGE, Action(ActionType.SEND_CHANNEL))[2].lines[0]


def test_the_title_and_text_of_a_screen_explain_it() -> None:
    role_title, role_text = screen_texts(LANGUAGE, Action(ActionType.ROLE_ADD))
    message_title, message_text = screen_texts(LANGUAGE, Action(ActionType.REPLY))
    _, set_text = screen_texts(LANGUAGE, Action(ActionType.ROLE_SET))

    assert "Role action" in role_title and role_text.startswith("› ")
    assert "Message action" in message_title and message_text.startswith("› ")
    assert set_text.startswith(role_text) and len(set_text) > len(role_text)  # the group is explained


def test_the_pickers_start_with_what_is_chosen() -> None:
    action = Action(ActionType.ROLE_SET, roles=(1, 2))

    roles = role_select(LANGUAGE, action)
    channel = channel_select(LANGUAGE, Action(ActionType.SEND_CHANNEL, channel_id=7))

    assert [value.id for value in roles.default_values] == [1, 2]
    assert [value.id for value in channel.default_values] == [7]
    assert channel_select(LANGUAGE, Action(ActionType.SEND_CHANNEL)).default_values == []
    assert roles.max_values == 10 and roles.min_values == 1


# ------------------------------------------------------------------ the modal that writes the message


def _templates() -> TemplateChoices:
    return TemplateChoices(
        embed=[TemplateChoice("Welcome", "👋", "text", [{"title": "x"}])],
        container=[TemplateChoice("Rules", "📜", "", [{"kind": "text_display", "content": "x"}])],
    )


async def _submit_modal(
    modal: MessageContentModal, text: str, embed: str | None = None, container: str | None = None
) -> AsyncMock:
    modal.text_input = SimpleNamespace(value=text)  # type: ignore[assignment]
    if modal.embed_input is not None:
        modal.embed_input = SimpleNamespace(values=[embed] if embed else [])  # type: ignore[assignment]
    if modal.container_input is not None:
        modal.container_input = SimpleNamespace(values=[container] if container else [])  # type: ignore[assignment]
    await modal.on_submit(MagicMock())
    return modal.after  # type: ignore[return-value]


async def test_the_message_modal_hands_over_a_text() -> None:
    after = AsyncMock()
    modal = MessageContentModal(LANGUAGE, None, _templates(), after)

    await _submit_modal(modal, "  Hello {user}  ")

    assert after.await_args_list[-1].args[1:] == (MessagePayload("Hello {user}"), None)


async def test_the_message_modal_hands_over_a_snapshot_of_a_template() -> None:
    after = AsyncMock()
    await _submit_modal(MessageContentModal(LANGUAGE, None, _templates(), after), "", embed="Welcome")
    payload = after.await_args_list[-1].args[1]
    assert payload.kind is PayloadKind.EMBED and payload.template_name == "Welcome" and payload.text == "text"

    after = AsyncMock()
    await _submit_modal(MessageContentModal(LANGUAGE, None, _templates(), after), "", container="Rules")
    assert after.await_args_list[-1].args[1].kind is PayloadKind.CONTAINER


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_template_dropdowns_of_the_message_modal_have_the_placeholder_for_templates(
    language: SupportedLanguage,
) -> None:
    modal = MessageContentModal(language, None, _templates(), AsyncMock())

    expected = translate(language, "builder.placeholders.templates_select")
    assert modal.embed_input is not None and modal.container_input is not None
    assert modal.embed_input.placeholder == expected and modal.container_input.placeholder == expected
    assert "builder." not in expected  # the text exists in both languages


async def test_an_embed_template_brings_its_own_text_not_the_one_of_the_input() -> None:
    # the input starts with the example text of a new message action: it must not win over the text of the template
    after = AsyncMock()
    example = MessagePayload("Hello, {user} - welcome to {server}!")
    modal = MessageContentModal(LANGUAGE, example, _templates(), after)

    await _submit_modal(modal, example.text, embed="Welcome")

    payload = after.await_args_list[-1].args[1]
    assert payload.kind is PayloadKind.EMBED and payload.text == "text" and payload.data == [{"title": "x"}]


async def test_a_template_without_a_text_sends_none_even_if_the_input_has_one() -> None:
    after = AsyncMock()
    templates = TemplateChoices(embed=[TemplateChoice("Plain", "👋", "", [{"title": "x"}])])
    modal = MessageContentModal(LANGUAGE, MessagePayload("Example"), templates, after)

    await _submit_modal(modal, "Example", embed="Plain")

    assert after.await_args_list[-1].args[1].text == ""


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (None, None),
        (MessagePayload("Hello"), "Hello"),
        (MessagePayload("text", PayloadKind.EMBED, "Welcome", [{"title": "x"}]), None),  # that of the template, not to edit
        (MessagePayload("", PayloadKind.CONTAINER, "Rules", [{"kind": "text_display"}]), None),
    ],
)
def test_the_input_of_the_message_modal_starts_with_the_text_only_if_it_is_a_text(
    payload: MessagePayload | None, expected: str | None
) -> None:
    modal = MessageContentModal(LANGUAGE, payload, _templates(), AsyncMock())

    assert modal.text_input.default == expected


async def test_the_message_modal_refuses_nothing_and_two_templates() -> None:
    empty = AsyncMock()
    await _submit_modal(MessageContentModal(LANGUAGE, None, _templates(), empty), "   ")
    assert empty.await_args_list[-1].args[1] is None and "Message Missing" in empty.await_args_list[-1].args[2]

    both = AsyncMock()
    await _submit_modal(MessageContentModal(LANGUAGE, None, _templates(), both), "", embed="Welcome", container="Rules")
    assert both.await_args_list[-1].args[1] is None and "One Template" in both.await_args_list[-1].args[2]

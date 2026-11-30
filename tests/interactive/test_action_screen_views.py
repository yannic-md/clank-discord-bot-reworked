from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import ChannelSelect, RoleSelect, Select

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.editor import action_screens
from features.misc.builder.interactive.editor.action_screens import (
    MESSAGE_TYPES,
    ROLE_TYPES,
)
from features.misc.builder.interactive.editor.describe import (
    ACTION_GROUPS,
    BULLET,
    BULLET_ACTIVE,
)
from features.misc.builder.interactive.editor.modals import MessageContentModal
from features.misc.builder.interactive.editor.screens import action_editors
from features.misc.builder.interactive.models import (
    MAX_ACTIONS_PER_ITEM,
    Action,
    ActionType,
    Condition,
    ConditionType,
    ItemConfig,
    MessagePayload,
    PayloadKind,
)
from features.misc.builder.interactive.outgoing.templates import TemplateChoices
from features.misc.builder.interactive.roles import RoleProblem
from tests.interactive.screen_support import (
    button_item,
    children_of,
    choose_value,
    click_button,
    make_interaction,
    make_role,
    shown_view,
    view_text,
)

LANGUAGE = SupportedLanguage.ENGLISH


def test_the_actions_screen_leads_with_roles_message_delete_and_form(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    view = screens.views.ItemActionsView(screens.session, button.id)

    (dropdown,) = [s for s in children_of(view, Select) if "Add an action" in (s.placeholder or "")]
    assert [option.value for option in dropdown.options] == list(ACTION_GROUPS)
    assert "Actions" in view_text(view) and "Gamer" not in view_text(view)  # no name in the title
    assert "No actions yet" not in view_text(view)  # the dropdown already says so


async def test_adding_roles_or_a_message_opens_their_screen_and_changes_nothing(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    view = screens.views.ItemActionsView(screens.session, button.id)
    (dropdown,) = [s for s in children_of(view, Select) if "Add an action" in (s.placeholder or "")]

    roles = await choose_value(dropdown, "roles")
    message = await choose_value(dropdown, "message")

    assert isinstance(shown_view(roles), screens.views.RoleActionView)
    assert isinstance(shown_view(message), screens.views.MessageActionView)
    assert button.config.actions == []


async def test_adding_is_refused_on_the_list_when_there_is_no_room(screens: SimpleNamespace) -> None:
    full = button_item(screens, *[Action(ActionType.ROLE_ADD, roles=(n,)) for n in range(MAX_ACTIONS_PER_ITEM)])
    opens = button_item(screens, Action(ActionType.OPEN_FORM, form_id=1))

    for button, expected in ((full, "Too Many Actions"), (opens, "Only the Form")):
        view = screens.views.ItemActionsView(screens.session, button.id)
        (dropdown,) = [s for s in children_of(view, Select) if "Add an action" in (s.placeholder or "")] or [None]
        if dropdown is None or dropdown.disabled:
            continue  # a full list has no add dropdown to use
        interaction = await choose_value(dropdown, "roles")
        assert isinstance(shown_view(interaction), screens.views.ItemActionsView) and expected in view_text(
            shown_view(interaction)
        )


async def test_the_edit_button_leads_to_the_screen_of_the_selected_action(screens: SimpleNamespace) -> None:
    button = button_item(
        screens, Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.REPLY, payload=MessagePayload("hi"))
    )

    roles = await click_button(screens.views.ItemActionsView(screens.session, button.id, active_index=0), "Edit")
    message = await click_button(screens.views.ItemActionsView(screens.session, button.id, active_index=1), "Edit")

    assert isinstance(shown_view(roles), screens.views.RoleActionView) and "<@&1>" in view_text(shown_view(roles))
    assert isinstance(shown_view(message), screens.views.MessageActionView) and "hi" in view_text(shown_view(message))


def test_the_role_screen_shows_the_type_and_the_pickers(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    view = screens.views.RoleActionView(screens.session, button.id)

    assert "Role action" in view_text(view) and "`ADD ROLES`" in view_text(view)
    (type_select,) = children_of(view, Select)
    assert [option.value for option in type_select.options] == [t.value for t in ROLE_TYPES]
    assert [option.default for option in type_select.options] == [True, False, False, False]
    assert len(children_of(view, RoleSelect)) == 1

    setting = screens.views.RoleActionView(screens.session, button.id, action=Action(ActionType.ROLE_SET, roles=(4,)))
    assert len(children_of(setting, RoleSelect)) == 1 and "Group" not in view_text(setting)


async def test_a_role_action_is_built_on_the_screen_and_only_saved_with_save(
    screens: SimpleNamespace, allowed: None
) -> None:
    button = button_item(screens)
    view = screens.views.RoleActionView(screens.session, button.id)

    typed = await choose_value(children_of(view, Select)[0], "role_toggle")
    picked = await choose_value(children_of(shown_view(typed), RoleSelect)[0], make_role(1), make_role(2))
    assert button.config.actions == []
    assert "TOGGLE ROLES" in view_text(shown_view(picked)) and "<@&1>, <@&2>" in view_text(shown_view(picked))

    saved = await click_button(shown_view(picked), "Save")

    assert button.config.actions == [Action(ActionType.ROLE_TOGGLE, roles=(1, 2))]
    assert isinstance(shown_view(saved), screens.views.ItemActionsView)


async def test_saving_without_roles_says_what_is_missing_and_stores_nothing(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await click_button(view, "Save")

    shown = shown_view(interaction)
    assert isinstance(shown, screens.views.RoleActionView) and "Roles Missing" in view_text(shown)
    assert button.config.actions == []


async def test_a_role_above_the_user_is_refused_on_the_screen(
    screens: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(
        action_screens, "role_problem", lambda role, creator, bot: RoleProblem.ABOVE_CREATOR if role.id == 2 else None
    )
    button = button_item(screens)
    view = screens.views.RoleActionView(screens.session, button.id)

    interaction = await choose_value(children_of(view, RoleSelect)[0], make_role(1), make_role(2))

    shown = shown_view(interaction)
    assert "<@&2>" in view_text(shown) and "<@&1>, <@&2>" not in view_text(shown)  # nothing was taken over


async def test_a_set_role_action_is_saved_with_the_chosen_roles_only(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens)
    view = screens.views.RoleActionView(screens.session, button.id)

    typed = await choose_value(children_of(view, Select)[0], "role_set")
    picked = await choose_value(children_of(shown_view(typed), RoleSelect)[0], make_role(1), make_role(2))
    assert len(children_of(shown_view(picked), RoleSelect)) == 1  # no group to pick
    assert "all other roles of the user are removed" in view_text(shown_view(picked)).lower()
    await click_button(shown_view(picked), "Save")

    assert button.config.actions == [Action(ActionType.ROLE_SET, roles=(1, 2))]


async def test_leaving_a_screen_without_saving_discards_the_changes(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(screens, Action(ActionType.ROLE_ADD, roles=(5,)))
    view = screens.views.RoleActionView(screens.session, button.id, index=0)
    changed = await choose_value(children_of(view, Select)[0], "role_remove")

    left = await click_button(shown_view(changed), "Back")

    assert isinstance(shown_view(left), screens.views.ItemActionsView)
    assert button.config.actions == [Action(ActionType.ROLE_ADD, roles=(5,))]


async def test_changing_a_saved_role_action_replaces_it_in_place(screens: SimpleNamespace, allowed: None) -> None:
    button = button_item(
        screens, Action(ActionType.ROLE_ADD, roles=(5,)), Action(ActionType.REPLY, payload=MessagePayload("hi"))
    )
    view = screens.views.RoleActionView(screens.session, button.id, index=0)
    assert "<@&5>" in view_text(view)

    changed = await choose_value(children_of(view, Select)[0], "role_remove")
    await click_button(shown_view(changed), "Save")

    assert [action.type for action in button.config.actions] == [ActionType.ROLE_REMOVE, ActionType.REPLY]
    assert button.config.actions[0].roles == (5,)


def test_the_message_screen_shows_the_type_and_a_channel_picker_only_for_channel_messages(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    reply = screens.views.MessageActionView(screens.session, button.id)
    channel = screens.views.MessageActionView(
        screens.session,
        button.id,
        action=Action(ActionType.SEND_CHANNEL, channel_id=7),
    )

    assert "Message action" in view_text(reply) and "`REPLY TO MESSAGE`" in view_text(reply)
    assert [o.value for o in children_of(reply, Select)[0].options] == [t.value for t in MESSAGE_TYPES]
    assert children_of(reply, ChannelSelect) == [] and len(children_of(channel, ChannelSelect)) == 1
    assert "<#7>" in view_text(channel)


async def test_a_message_action_is_built_on_the_screen_and_saved(
    screens: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(action_editors, "load_template_choices", AsyncMock(return_value=TemplateChoices()))
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id)

    typed = await choose_value(children_of(view, Select)[0], "dm_user")
    opened = await click_button(shown_view(typed), "Edit message")
    modal = opened.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, MessageContentModal)
    submitted = make_interaction()
    modal.text_input = SimpleNamespace(value="Welcome {user}")  # type: ignore[assignment]
    await modal.on_submit(submitted)

    written = shown_view(submitted)
    assert "`SEND DIRECT MESSAGE`" in view_text(written) and "Welcome" in view_text(written)
    assert button.config.actions == []
    await click_button(written, "Save")
    assert button.config.actions == [Action(ActionType.DM_USER, payload=MessagePayload("Welcome {user}"))]


def test_a_message_with_a_template_names_it_and_does_not_show_its_text(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    embed = MessagePayload("Text of the template", PayloadKind.EMBED, "Welcome", [{"title": "x"}])
    container = MessagePayload("", PayloadKind.CONTAINER, "Rules", [{"kind": "text_display", "content": "x"}])

    for payload, named in ((embed, "Embed template `Welcome`"), (container, "Container template `Rules`")):
        view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY, payload=payload))

        text = view_text(view)
        assert named in text and "Text of the template" not in text


async def test_a_message_without_text_is_not_saved(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY))

    interaction = await click_button(view, "Save")

    assert "Message Missing" in view_text(shown_view(interaction)) and button.config.actions == []


async def test_a_channel_message_needs_a_channel_the_user_can_write_in(
    screens: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel = MagicMock(id=7, mention="<#7>")
    channel.permissions_for.return_value = SimpleNamespace(view_channel=True, send_messages=True)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(action_editors, "resolve_selected_channel", AsyncMock(return_value=channel))
    button = button_item(screens)
    working = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"))
    view = screens.views.MessageActionView(screens.session, button.id, action=working)

    unsaved = await click_button(view, "Save")
    assert "Channel Missing" in view_text(shown_view(unsaved))

    picked = await choose_value(children_of(view, ChannelSelect)[0], MagicMock())
    assert "<#7>" in view_text(shown_view(picked))
    await click_button(shown_view(picked), "Save")
    assert button.config.actions == [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)]

    channel.permissions_for.return_value = SimpleNamespace(view_channel=True, send_messages=False)
    refused = await choose_value(children_of(view, ChannelSelect)[0], MagicMock())
    assert "No Access" in view_text(shown_view(refused))


async def test_two_replies_do_not_fit_one_button(screens: SimpleNamespace) -> None:
    button = button_item(screens, Action(ActionType.REPLY, payload=MessagePayload("first")))
    view = screens.views.MessageActionView(
        screens.session,
        button.id,
        action=Action(ActionType.DM_USER, payload=MessagePayload("second")),
    )
    view_reply = screens.views.MessageActionView(
        screens.session,
        button.id,
        action=Action(ActionType.REPLY, payload=MessagePayload("again")),
    )

    saved = await click_button(view, "Save")  # a direct message does not answer the click, so it fits
    refused = await click_button(view_reply, "Save")

    assert isinstance(shown_view(saved), screens.views.ItemActionsView) and len(button.config.actions) == 2
    assert "Too Many Replies" in view_text(shown_view(refused)) and len(button.config.actions) == 2


async def test_the_actions_of_a_form_use_the_same_screens(screens: SimpleNamespace, allowed: None) -> None:
    library = screens.session.library
    form = library.new_draft(DraftKind.FORM, label="Apply")
    view = screens.views.ItemActionsView(screens.session, form.id)

    (dropdown,) = [s for s in children_of(view, Select) if "Add an action" in (s.placeholder or "")]
    assert [option.value for option in dropdown.options] == ["roles", "message", "delete_message"]

    opened = await choose_value(dropdown, "roles")
    picked = await choose_value(children_of(shown_view(opened), RoleSelect)[0], make_role(3))
    await click_button(shown_view(picked), "Save")
    assert form.config.actions == [Action(ActionType.ROLE_ADD, roles=(3,))]


# ------------------------------------------------------------------ errors of the creating modal


async def test_a_refused_new_element_reports_the_reason_on_the_screen_that_asked(screens: SimpleNamespace) -> None:
    session = screens.session
    kinds = screens.views.ElementKindView(session)
    (dropdown,) = children_of(kinds, Select)
    opened = await choose_value(dropdown, "button")
    modal = opened.response.send_modal.await_args_list[-1].args[0]
    modal.label_input = SimpleNamespace(value="")
    modal.emoji_input = SimpleNamespace(value="")
    modal.style_input = SimpleNamespace(value="primary")
    submitted = make_interaction()
    submitted.guild.emojis = []

    await modal.on_submit(submitted)

    shown = shown_view(submitted)
    assert isinstance(shown, screens.views.ElementKindView)  # not the "Buttons & Dropdowns" screen
    assert "Empty Button" in view_text(shown) and session.library.elements() == []


async def test_a_new_element_that_works_leads_to_its_own_screen(screens: SimpleNamespace) -> None:
    session = screens.session
    (dropdown,) = children_of(screens.views.ElementKindView(session), Select)
    opened = await choose_value(dropdown, "button")
    modal = opened.response.send_modal.await_args_list[-1].args[0]
    modal.label_input = SimpleNamespace(value="Gamer")
    modal.emoji_input = SimpleNamespace(value="")
    modal.style_input = SimpleNamespace(value="primary")
    submitted = make_interaction()
    submitted.guild.emojis = []

    await modal.on_submit(submitted)

    assert isinstance(shown_view(submitted), screens.views.InteractiveHubView)
    assert session.active_item_id == session.library.elements()[0].id


# ------------------------------------------------------------------ the screen of the conditions


def _conditions(screens: SimpleNamespace, *conditions: Condition) -> object:
    draft = screens.session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    draft.config.conditions.extend(conditions)
    return draft


def test_the_conditions_screen_has_no_name_in_its_title_and_no_empty_text(screens: SimpleNamespace) -> None:
    button = _conditions(screens)

    view = screens.views.ItemConditionsView(screens.session, button.id)  # type: ignore[attr-defined]

    text = view_text(view)
    assert "Restrictions" in text and "Gamer" not in text
    assert "None - everyone" not in text and "Set restrictions" not in text  # no list, so no heading either


def test_the_conditions_are_listed_under_a_small_title(screens: SimpleNamespace) -> None:
    button = _conditions(screens, Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5))

    view = screens.views.ItemConditionsView(screens.session, button.id, active_index=0)  # type: ignore[attr-defined]

    text = view_text(view)
    description, _, listing = text.partition("**Set restrictions:**")
    assert listing and "Once per person" in listing and "Cooldown" in listing
    assert description.rstrip(" ").endswith("\n")  # a blank line separates the description from the list


def test_the_add_dropdown_stops_at_three_conditions(screens: SimpleNamespace) -> None:
    three = _conditions(
        screens,
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
        Condition(ConditionType.ACCOUNT_AGE, amount=7),
    )
    two = _conditions(screens, Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5))

    full = screens.views.ItemConditionsView(screens.session, three.id)  # type: ignore[attr-defined]
    free = screens.views.ItemConditionsView(screens.session, two.id)  # type: ignore[attr-defined]

    (full_add,) = [s for s in children_of(full, Select) if "limit" in (s.placeholder or "").lower()]
    assert full_add.disabled is True
    (free_add,) = [s for s in children_of(free, Select) if "Add a restriction" in (s.placeholder or "")]
    assert free_add.disabled is False


# ------------------------------------------------------------------ the dropdown of permissions


def test_the_permission_condition_is_a_dropdown_of_the_permissions_servers_use() -> None:
    from features.misc.builder.interactive.editor.modals import ConditionModal

    modal = ConditionModal(LANGUAGE, ItemConfig(), None, ConditionType.PERMISSIONS, None, AsyncMock())

    dropdown = modal.permissions_input
    assert isinstance(dropdown, Select) and dropdown.min_values == 1
    assert dropdown.max_values == len(dropdown.options) == 24
    labels = {option.value: option.label for option in dropdown.options}
    assert labels["manage_messages"] == "Manage Messages" and labels["send_messages"] == "Send Messages"
    assert all(0 < len(label) <= 100 for label in labels.values())


async def test_the_chosen_permissions_become_the_condition() -> None:
    from features.misc.builder.interactive.editor.modals import ConditionModal

    config = ItemConfig()
    after = AsyncMock()
    modal = ConditionModal(LANGUAGE, config, None, ConditionType.PERMISSIONS, None, after)
    modal.permissions_input = SimpleNamespace(values=["manage_roles", "attach_files"])  # type: ignore[assignment]

    await modal.on_submit(MagicMock())

    assert config.conditions == [Condition(ConditionType.PERMISSIONS, permissions=("manage_roles", "attach_files"))]
    after.assert_awaited_once()
    assert after.await_args_list[-1].args[1] is None


async def test_deleting_the_message_needs_a_free_place_for_its_restriction() -> None:
    from features.misc.builder.interactive.editor.ui import open_action_editor

    three = [
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
        Condition(ConditionType.ACCOUNT_AGE, amount=7),
    ]
    crowded = ItemConfig(conditions=list(three))
    after = AsyncMock()

    await open_action_editor(make_interaction(), LANGUAGE, crowded, [], ActionType.DELETE_MESSAGE, None, after)

    assert crowded.actions == [] and crowded.conditions == three
    assert "Restriction Needed" in after.await_args_list[-1].args[1]

    room = ItemConfig(conditions=three[:2])
    await open_action_editor(make_interaction(), LANGUAGE, room, [], ActionType.DELETE_MESSAGE, None, AsyncMock())
    assert [action.type for action in room.actions] == [ActionType.DELETE_MESSAGE]
    assert [c.type for c in room.conditions][-1] is ConditionType.PERMISSIONS


def test_the_list_of_the_conditions_screen_uses_the_same_bullets_as_the_element_summary(screens: SimpleNamespace) -> None:
    button = _conditions(screens, Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5))

    view = screens.views.ItemConditionsView(screens.session, button.id, active_index=0)  # type: ignore[attr-defined]

    text = view_text(view)
    assert f"{BULLET_ACTIVE} " in text and f"{BULLET} " in text  # the selected one is marked, the others bulleted

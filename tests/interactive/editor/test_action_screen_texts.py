import re
from types import SimpleNamespace
from typing import Any

import discord
import pytest
from discord.ui import Button, Select

from core.discord_api.limits import MAX_MESSAGE_CONTENT
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.interactive.draft import DraftKind
from features.misc.builder.interactive.editor.action_screens import (
    MESSAGE_SECTION_EMOJIS,
    MESSAGE_TYPES,
    ROLE_SECTION_EMOJIS,
    message_preview,
    message_sections,
    new_message_action,
    role_sections,
)
from features.misc.builder.interactive.editor.describe import (
    BLANK_LINE,
    BULLET,
    BULLET_ACTIVE,
)
from features.misc.builder.interactive.models import (
    MAX_ACTIONS_PER_ITEM,
    Action,
    ActionType,
    Condition,
    ConditionType,
    ItemConfig,
    MessagePayload,
    Question,
)
from features.misc.builder.interactive.outgoing.variables import VARIABLES
from tests.interactive.fakes import sample_author, sample_channel
from tests.interactive.screen_support import (
    AnyView,
    box_parts,
    button_item,
    children_of,
    click_button,
    make_interaction,
    shown_view,
    view_text,
)

LANGUAGE = SupportedLanguage.ENGLISH


# ------------------------------------------------------------------ blank lines and the title of the list


def _embed_of(view: Any) -> discord.Embed:
    return view.embeds[0]


def test_the_role_screen_leaves_a_blank_line_below_the_info_text_and_sets_the_roles_apart(
    screens: SimpleNamespace,
) -> None:
    button = button_item(screens)
    action = Action(ActionType.ROLE_ADD, roles=(1, 2))

    view = screens.views.RoleActionView(screens.session, button.id, action=action)

    if screens.name == "embed":
        embed = _embed_of(view)
        assert (embed.description or "").endswith(f"\n{BLANK_LINE}")  # below the info text
        kind, roles = embed.fields
        assert (kind.value or "").endswith(BLANK_LINE)  # the roles start a row of their own, a blank line above
        assert not (roles.value or "").endswith(BLANK_LINE)
    else:
        head, divider, role_box = box_parts(view)
        assert f"\n\n`{ROLE_SECTION_EMOJIS['type']}`" in head  # info text, blank line, type
        assert head.endswith("`ADD ROLES`") and divider == "---"  # a divider line, not a blank one, sets the roles apart
        assert role_box.startswith(f"`{ROLE_SECTION_EMOJIS['roles']}`")


def test_the_message_screen_leaves_blank_lines_and_sets_the_message_apart(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)

    view = screens.views.MessageActionView(screens.session, button.id, action=action)

    if screens.name == "embed":
        embed = _embed_of(view)
        assert (embed.description or "").endswith(f"\n{BLANK_LINE}")
        kind, message, channel = embed.fields
        assert (kind.value or "").endswith(BLANK_LINE) and (message.value or "").endswith(BLANK_LINE)
        assert not (channel.value or "").endswith(BLANK_LINE)
    else:
        head, divider, message_box = box_parts(view)
        assert f"\n\n`{MESSAGE_SECTION_EMOJIS['type']}`" in head  # the variables, a blank line, the type
        assert divider == "---" and message_box.startswith(
            f"`{MESSAGE_SECTION_EMOJIS['message']}`"
        )  # the message below a divider
        assert f"\n\n`{MESSAGE_SECTION_EMOJIS['channel']}`" in message_box  # the channel after a blank line


def test_the_summary_of_a_message_action_spaces_its_message_and_channel() -> None:
    sections = message_sections(LANGUAGE, Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7))

    assert [section.spaced for section in sections] == [False, True, True]
    assert [section.spaced for section in message_sections(LANGUAGE, Action(ActionType.REPLY))] == [False, True]


def test_the_set_role_screen_warns_that_every_other_role_goes(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    setting = screens.views.RoleActionView(screens.session, button.id, action=Action(ActionType.ROLE_SET, roles=(1,)))
    adding = screens.views.RoleActionView(screens.session, button.id, action=Action(ActionType.ROLE_ADD, roles=(1,)))

    assert "All other roles of the user are removed" in view_text(setting)
    assert "All other roles" not in view_text(adding)


def test_the_actions_screen_titles_the_list_of_set_actions_like_the_conditions_screen(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    empty = screens.views.ItemActionsView(screens.session, button.id)
    button.config.actions.extend(
        [Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.REPLY, payload=MessagePayload("hi"))]
    )

    listed = screens.views.ItemActionsView(screens.session, button.id, active_index=0)

    assert "Set actions" not in view_text(empty)  # nothing to list yet, so no title either
    text = view_text(listed)
    assert "**Set actions:**" in text
    assert text.index("**Set actions:**") < text.index(f"{BULLET_ACTIVE} 1.") < text.index(f"{BULLET} 2.")


def test_the_actions_description_names_no_maximum(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    view = screens.views.ItemActionsView(screens.session, button.id)

    assert "{max}" not in view_text(view) and str(MAX_ACTIONS_PER_ITEM) not in view_text(view)


# ------------------------------------------------------------------ the role type in capitals, the names in the dropdowns


@pytest.mark.parametrize(
    ("language", "roles", "expected"),
    [
        (SupportedLanguage.GERMAN, (1, 2), "`ROLLEN HINZUFÜGEN`"),
        (SupportedLanguage.ENGLISH, (1, 2), "`ADD ROLES`"),
        (SupportedLanguage.GERMAN, (1,), "`ROLLE HINZUFÜGEN`"),
        (SupportedLanguage.ENGLISH, (1,), "`ADD ROLE`"),
    ],
)
def test_the_type_of_a_role_action_is_written_in_capitals_in_a_code_span(
    language: SupportedLanguage, roles: tuple[int, ...], expected: str
) -> None:
    sections = role_sections(language, Action(ActionType.ROLE_ADD, roles=roles))

    assert sections[0].lines == [expected]
    setting = role_sections(language, Action(ActionType.ROLE_SET, roles=(1,)))[0].lines[0]
    assert setting.startswith("`") and setting.endswith("`") and setting.strip("`").isupper()


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_type_of_a_message_action_is_written_in_capitals_in_a_code_span(language: SupportedLanguage) -> None:
    for action_type in MESSAGE_TYPES:
        sections = message_sections(language, Action(action_type, payload=MessagePayload("hi")))
        name = translate(language, f"builder.interactive.editor.action_name.{action_type.value}")

        assert sections[0].lines == [f"`{name.upper()}`"]
        assert sections[0].lines[0].strip("`").isupper()

    english = message_sections(SupportedLanguage.ENGLISH, Action(ActionType.DM_USER, payload=MessagePayload("hi")))
    assert english[0].lines == ["`SEND DIRECT MESSAGE`"]


def test_the_switch_dropdowns_name_the_actions_and_conditions(screens: SimpleNamespace) -> None:
    button = button_item(
        screens, Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.REPLY, payload=MessagePayload("hi"))
    )
    button.config.conditions.extend([Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5)])

    actions = screens.views.ItemActionsView(screens.session, button.id)
    conditions = screens.views.ItemConditionsView(screens.session, button.id)

    action_labels = [option.label for select in children_of(actions, Select) for option in select.options]
    condition_labels = [option.label for select in children_of(conditions, Select) for option in select.options]
    assert "1. Add role" in action_labels and "2. Reply to message" in action_labels  # one role: the singular
    assert "Once per person" in condition_labels  # a real name, not the path of a missing translation
    assert not any("builder." in label for label in [*action_labels, *condition_labels])


# ------------------------------------------------------------------ the message screen: variables and message


def _info_text(view: AnyView) -> str:
    """The info text of a screen: the description of the embed, or the text above the parts of the summary."""
    if hasattr(view, "info_embed"):
        return view.info_embed.description or ""
    return view_text(view)


def _message_field(view: AnyView) -> str:
    """The text the screen shows as the message of the action (an embed: the value of its field)."""
    if hasattr(view, "info_embed"):
        return next(
            (field.value or "") for field in _embed_of(view).fields if (field.name or "").endswith("Message content")
        )
    return view_text(view).split("~ **Message content:**\n", 1)[1]  # the message is the last part of the summary


def test_the_message_screen_lists_the_supported_variables_in_its_info_text(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    view = screens.views.MessageActionView(screens.session, button.id)

    info = _info_text(view)
    assert "**Supported variables:**\n> `{user}` - mentions the person\n> `{user.name}` - " in info
    assert "> `{server.members}` - " in info and "> `{date}` - " in info
    assert "{answers}" not in info  # there are no answers outside of a form


def test_what_a_form_does_may_use_the_answers_and_says_so(screens: SimpleNamespace) -> None:
    form = screens.session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])

    view = screens.views.MessageActionView(screens.session, form.id)

    assert "> `{answers}` - " in _info_text(view) and "> `{answer.1}` - " in _info_text(view)


def test_the_message_is_shown_as_written_with_test_data_for_the_variables(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    payload = MessagePayload("# Hello {user.name}\n**bold** on {server} ({user})")

    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY, payload=payload))

    # The bot stands in for the person; no quote mark, no quotation marks.
    assert _message_field(view) == "# Hello Yannic\n**bold** on Clank HQ (<@5>)"


def test_the_answers_of_a_form_are_shown_as_sample_answers(screens: SimpleNamespace) -> None:
    form = screens.session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?"), Question("Why?")])
    payload = MessagePayload("{answers}\nFirst: {answer.1}")

    view = screens.views.MessageActionView(screens.session, form.id, action=Action(ActionType.REPLY, payload=payload))

    shown = _message_field(view)
    assert "**Name?**\nSample answer 1\n\n**Why?**\nSample answer 2\nFirst: Sample answer 1" in shown


def test_a_message_without_variables_looks_the_same_as_it_was_written(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    text = "Just *some* text, with {braces} and a <#123> mention."

    view = screens.views.MessageActionView(
        screens.session, button.id, action=Action(ActionType.REPLY, payload=MessagePayload(text))
    )

    assert text in _message_field(view) and f'"{text}"' not in _message_field(view)


# ------------------------------------------------------------------ moving actions needs at least two


def _move_buttons(view: AnyView) -> dict[str, Button[Any]]:
    found: dict[str, Button[Any]] = {}
    for child in view.walk_children():
        if isinstance(child, Button) and str(child.emoji) in ("⬆️", "⬇️"):
            found["up" if str(child.emoji) == "⬆️" else "down"] = child
    return found


def test_up_and_down_only_show_once_there_are_two_actions(screens: SimpleNamespace) -> None:
    none = button_item(screens)
    one = button_item(screens, Action(ActionType.ROLE_ADD, roles=(1,)))
    two = button_item(screens, Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.ROLE_REMOVE, roles=(2,)))

    views = [screens.views.ItemActionsView(screens.session, item.id) for item in (none, one, two)]

    assert _move_buttons(views[0]) == {} and _move_buttons(views[1]) == {}
    assert set(_move_buttons(views[2])) == {"up", "down"}


def test_with_two_actions_the_first_cannot_go_up_and_the_last_cannot_go_down(screens: SimpleNamespace) -> None:
    two = button_item(screens, Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.ROLE_REMOVE, roles=(2,)))

    first = _move_buttons(screens.views.ItemActionsView(screens.session, two.id, active_index=0))
    last = _move_buttons(screens.views.ItemActionsView(screens.session, two.id, active_index=1))

    assert first["up"].disabled and not first["down"].disabled
    assert not last["up"].disabled and last["down"].disabled


async def test_moving_an_action_swaps_it_with_its_neighbour(screens: SimpleNamespace) -> None:
    add, remove = Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.ROLE_REMOVE, roles=(2,))
    button = button_item(screens, add, remove)
    view = screens.views.ItemActionsView(screens.session, button.id, active_index=0)

    interaction = make_interaction()
    await _move_buttons(view)["down"].callback(interaction)

    assert button.config.actions == [remove, add]
    assert len(_move_buttons(shown_view(interaction))) == 2


# ------------------------------------------------------------------ button order, starting text, preview


def _type_of(view: AnyView) -> str:
    """The type the type dropdown of an action screen shows as chosen."""
    return next(option.value for option in children_of(view, Select)[0].options if option.default)


def _button_labels(view: AnyView) -> list[str]:
    return [child.label or "" for child in view.walk_children() if isinstance(child, discord.ui.Button)]


def test_the_message_is_edited_before_it_is_saved(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    labels = _button_labels(screens.views.MessageActionView(screens.session, button.id))

    assert labels == ["Back", "Edit message", "Template", "Save"]  # the ways to write the message sit left of "Save"


def test_the_role_screen_keeps_back_and_save_side_by_side(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    labels = _button_labels(screens.views.RoleActionView(screens.session, button.id))

    assert labels == ["Back", "Save"]


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_starting_text_is_an_example_that_uses_some_variables(language: SupportedLanguage) -> None:
    action = new_message_action(language, ItemConfig())
    text = action.payload.text if action.payload is not None else ""

    used = set(re.findall(r"\{([^{}]+)}", text))
    assert {"user", "server"} <= used and len(used) >= 4
    assert used <= set(VARIABLES)  # nothing in it is left unfilled
    assert 0 < len(text) < 400 and len(text) < MAX_MESSAGE_CONTENT
    assert "{" not in message_preview(language, sample_author(), sample_channel())(text)


def test_the_starting_text_follows_the_language() -> None:
    texts = {
        language: new_message_action(language, ItemConfig()).payload.text  # type: ignore[union-attr]
        for language in SupportedLanguage
    }

    assert len(set(texts.values())) == len(SupportedLanguage)


def test_a_new_message_screen_shows_the_starting_text_with_the_person_who_sets_it_up(screens: SimpleNamespace) -> None:
    button = button_item(screens)

    view = screens.views.MessageActionView(screens.session, button.id)

    shown = _message_field(view)
    assert shown.startswith("Hello, <@5> 👋 - Welcome") and "**Clank HQ**" in shown and "one of 42 members" in shown
    assert "{" not in shown


async def test_the_starting_text_can_be_saved_as_it_is(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id)

    await click_button(view, "Save")

    (saved,) = button.config.actions
    assert saved.type is ActionType.REPLY
    assert saved.payload == new_message_action(LANGUAGE, ItemConfig()).payload  # the variables are saved, not their values


def test_editing_an_action_does_not_bring_the_starting_text_back(screens: SimpleNamespace) -> None:
    button = button_item(screens, Action(ActionType.REPLY, payload=MessagePayload("My own text")))

    view = screens.views.MessageActionView(screens.session, button.id, index=0)

    assert _message_field(view) == "My own text"


def test_a_second_message_starts_with_the_example_as_a_direct_message(screens: SimpleNamespace) -> None:
    button = button_item(screens, Action(ActionType.REPLY, payload=MessagePayload("hi")))

    view = screens.views.MessageActionView(screens.session, button.id)

    assert _type_of(view) == "dm_user" and _message_field(view).startswith("Hello, <@5> 👋")


def test_the_message_is_previewed_for_the_person_who_sets_it_up_not_for_the_bot(screens: SimpleNamespace) -> None:
    other = sample_author()
    other.mention, other.display_name, other.name, other.id = "<@77>", "Alex", "alex77", 77
    screens.session.slashcmd_author = other
    button = button_item(screens)
    payload = MessagePayload("{user} / {user.name} / {user.username} / {user.id}")

    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY, payload=payload))

    assert _message_field(view) == "<@77> / Alex / alex77 / 77"

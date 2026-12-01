from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind
from features.misc.builder.container.session import ContainerBuilderSession

# noinspection PyProtectedMember
from features.misc.builder.container.util.message_import import _convert_component
from features.misc.builder.container.util.placement import place_item as place_in_container
from features.misc.builder.container.util.render import StaticLayoutView, final_items
from features.misc.builder.container.util.templates import node_to_data, nodes_from_data
from features.misc.builder.container.util.tree import non_empty_nodes
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import build_view, import_rows, restore_rows, rows_to_data
from features.misc.builder.embed.util.placement import place_item as place_in_embed
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import (
    BUTTONS_PER_ROW,
    DraftKind,
    InteractiveLibrary,
    ItemDraft,
    row_has_room,
)
from features.misc.builder.interactive.editor.render import final_component, preview_component
from features.misc.builder.interactive.editor.ui import (
    delete_condition,
    open_action_editor,
    open_condition_editor,
    sendable_problem,
)
from features.misc.builder.interactive.models import (
    MESSAGE_ACTIONS,
    ROLE_ACTIONS,
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
    ItemConfig,
    MessagePayload,
    OptionConfig,
    PayloadKind,
    SelectConfig,
    SelectMode,
    validate_config,
    validate_select_config,
)
from tests.interactive.screen_support import AnyView, component_total

LANGUAGE = SupportedLanguage.ENGLISH


def _library_with_select(mode: SelectMode = SelectMode.STRINGS) -> tuple[InteractiveLibrary, ItemDraft]:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=mode, placeholder="Pick", max_values=2)
    if mode is SelectMode.ROLES:
        select.add_option("Gamers", role_id=10)
        select.add_option("Artists", emoji="🎨", role_id=11)
    else:
        red = select.add_option("Red", emoji="🔴", description="warm")
        red.config.actions.append(Action(ActionType.REPLY, payload=MessagePayload("red!")))
        select.add_option("Blue").config.conditions.append(Condition(ConditionType.COOLDOWN, amount=5))
    return library, select


# ------------------------------------------------------------------ models


def test_a_payload_survives_a_round_trip() -> None:
    text = MessagePayload("hello {user}")
    embed = MessagePayload("content", PayloadKind.EMBED, "Welcome", [{"title": "Hi"}])
    for payload in (text, embed):
        assert MessagePayload.from_data(payload.to_data()) == payload

    assert MessagePayload.from_data({"kind": "nonsense"}) is None
    assert MessagePayload.from_data("garbage") is None
    assert MessagePayload("  ").is_empty and not text.is_empty
    assert MessagePayload("", PayloadKind.CONTAINER, "x", []).is_empty


def test_message_actions_round_trip_with_their_payload_and_channel() -> None:
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=77)

    assert Action.from_data(action.to_data()) == action
    assert Action.from_data(Action(ActionType.DELETE_MESSAGE).to_data()) == Action(ActionType.DELETE_MESSAGE)


def test_message_actions_need_a_message_and_a_channel() -> None:
    config = ItemConfig(
        actions=[Action(ActionType.REPLY), Action(ActionType.SEND_CHANNEL, payload=MessagePayload("x"))],
        conditions=[],
    )

    problems = validate_config(config)

    assert ConfigProblem.PAYLOAD_EMPTY in problems and ConfigProblem.CHANNEL_MISSING in problems


def test_a_reply_is_the_only_responding_action_and_deleting_needs_a_restriction() -> None:
    reply = Action(ActionType.REPLY, payload=MessagePayload("x"))
    assert ConfigProblem.TOO_MANY_RESPONDING_ACTIONS in validate_config(ItemConfig(actions=[reply, reply]))

    delete = ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)])
    assert validate_config(delete) == [ConfigProblem.DELETE_WITHOUT_RESTRICTION]

    delete.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(1,)))
    assert validate_config(delete) == []

    # A dropdown's own restriction counts for its options.
    inherited = [Condition(ConditionType.PERMISSIONS, permissions=("manage_messages",))]
    assert validate_config(ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)]), inherited=inherited) == []


def test_a_dropdown_config_survives_a_round_trip_and_is_validated() -> None:
    select = SelectConfig(
        mode=SelectMode.ROLES,
        conditions=[Condition(ConditionType.COOLDOWN, amount=3)],
        options=[OptionConfig("o1", role_id=10), OptionConfig("o2", role_id=11)],
    )

    assert SelectConfig.from_data(select.to_data()) == select
    assert select.option("o2") is select.options[1] and select.option("zzz") is None
    assert validate_select_config(select) == []

    select.options.append(OptionConfig("o3"))
    assert validate_select_config(select) == [ConfigProblem.OPTION_WITHOUT_ROLE]

    many = SelectConfig(options=[OptionConfig(f"o{n}") for n in range(26)])
    assert ConfigProblem.TOO_MANY_OPTIONS in validate_select_config(many)


def test_unusable_stored_dropdown_data_is_dropped() -> None:
    config = SelectConfig.from_data({"mode": "x", "options": [{"key": ""}, 5, {"key": "o1", "role_id": "a"}]})

    assert config.mode is SelectMode.STRINGS
    assert [option.key for option in config.options] == ["o1"] and config.options[0].role_id is None


# ------------------------------------------------------------------ drafts


def test_a_dropdown_draft_survives_a_round_trip_with_fresh_keys() -> None:
    _, select = _library_with_select()
    select.options[0].key = "weird-key"

    restored = ItemDraft.from_data(5, select.to_data())

    assert restored is not None and restored.is_select
    assert [option.key for option in restored.options] == ["o1", "o2"]
    assert [option.label for option in restored.options] == ["Red", "Blue"]
    assert restored.options[0].config.actions == select.options[0].config.actions
    assert restored.options[1].config.conditions == select.options[1].config.conditions
    assert (restored.placeholder, restored.max_values) == ("Pick", 2)


def test_the_selection_range_never_exceeds_what_is_offered() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, min_values=5, max_values=9)
    assert select.selection_range() == (1, 1)  # no options: a dropdown shows at least one

    select.add_option("a")
    select.add_option("b")
    assert select.selection_range() == (2, 2)
    select.min_values = 0
    assert select.selection_range() == (0, 2)


def test_what_the_database_keeps_of_a_dropdown_is_its_behaviour() -> None:
    _, select = _library_with_select()
    select.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))

    stored = SelectConfig.from_data(select.stored_config_data())

    assert stored.conditions == [Condition(ConditionType.ONCE_PER_USER)]
    assert [option.key for option in stored.options] == ["o1", "o2"]
    assert stored.options[0].config.actions[0].type is ActionType.REPLY


def test_a_row_holds_five_buttons_or_one_dropdown() -> None:
    library, select = _library_with_select()
    button = library.new_draft(DraftKind.BUTTON, label="x")

    assert row_has_room([], select) and row_has_room([], button)
    assert not row_has_room([button], select)
    assert not row_has_room([select], button)
    assert not row_has_room([select], select)
    assert row_has_room([button] * (BUTTONS_PER_ROW - 1), button)
    assert not row_has_room([button] * BUTTONS_PER_ROW, button)


def test_only_dropdowns_with_options_can_be_sent() -> None:
    library = InteractiveLibrary()
    empty = library.new_draft(DraftKind.SELECT)
    _, filled = _library_with_select()

    assert "no usable options" in (sendable_problem(LANGUAGE, [empty], library) or "")
    assert sendable_problem(LANGUAGE, [filled], library) is None
    broken = library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES)
    broken.add_option("no role")
    assert sendable_problem(LANGUAGE, [broken], library) is not None


# ------------------------------------------------------------------ rendering


async def test_a_dropdown_renders_as_a_preview_and_as_the_real_thing() -> None:
    _, select = _library_with_select()

    preview = preview_component(select)
    assert isinstance(preview, discord.ui.Select)
    assert [option.value for option in preview.options] == ["o1", "o2"]
    assert (preview.min_values, preview.max_values) == (1, 2)

    with pytest.raises(AssertionError):
        final_component(select)  # not stored yet

    select.db_id = 321
    real = final_component(select)
    assert real.custom_id == "isel:321"  # type: ignore[attr-defined]
    assert [option.label for option in real.item.options] == ["Red", "Blue"]  # type: ignore[attr-defined]


async def test_an_empty_dropdown_previews_disabled() -> None:
    preview = preview_component(InteractiveLibrary().new_draft(DraftKind.SELECT))

    assert isinstance(preview, discord.ui.Select) and preview.disabled and len(preview.options) == 1


# ------------------------------------------------------------------ placement


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=LANGUAGE,
    )


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=LANGUAGE,
    )


def test_a_dropdown_fills_a_row_of_the_container_message_on_its_own() -> None:
    session = _container_session()
    _, select = _library_with_select()
    session.library = select_library = InteractiveLibrary()
    select = select_library.new_draft(DraftKind.SELECT)
    select.add_option("a")
    button = select_library.new_draft(DraftKind.BUTTON, label="b")
    text = session.components[0]

    assert place_in_container(session, select, "new_row:root") is None
    row = session.components[-1]

    assert place_in_container(session, button, f"row:{row.id}") is not None  # the row is taken
    assert place_in_container(session, select, f"text:{text.id}") is not None  # no dropdown next to a text
    assert text.accessory_item_id is None
    assert place_in_container(session, button, "new_row:root") is None


def test_a_dropdown_without_options_is_not_placed() -> None:
    for session, place in ((_container_session(), place_in_container), (_embed_session(), place_in_embed)):
        select = session.library.new_draft(DraftKind.SELECT)
        target = "new_row:root" if isinstance(session, ContainerBuilderSession) else "new_row"

        assert place(session, select, target) is not None  # type: ignore[arg-type]


def test_a_dropdown_takes_a_whole_row_under_an_embed() -> None:
    session = _embed_session()
    library = session.library
    select = library.new_draft(DraftKind.SELECT)
    select.add_option("a")
    button = library.new_draft(DraftKind.BUTTON, label="b")

    assert place_in_embed(session, button, "new_row") is None
    assert place_in_embed(session, select, "row:0") is not None  # joins a row of buttons
    assert place_in_embed(session, select, "new_row") is None
    assert (
        place_in_embed(session, library.new_draft(DraftKind.LINK, label="l", url="https://example.com"), "row:1") is not None
    )
    assert session.button_rows == [[button.id], [select.id]]


# ------------------------------------------------------------------ screens


def _assert_valid(view: AnyView) -> None:
    assert component_total(view) <= 40 if isinstance(view, discord.ui.LayoutView) else len(view.children) <= 25
    assert view.to_components()


def _filled_container_session(mode: SelectMode) -> tuple[ContainerBuilderSession, ItemDraft]:
    session = _container_session()
    library, select = _library_with_select(mode)
    session.library = library
    session.active_item_id = select.id
    assert place_in_container(session, select, "new_row:root") is None
    return session, select


@pytest.mark.parametrize("mode", list(SelectMode))
@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_container_screen_of_a_dropdown_builds(mode: SelectMode, language: SupportedLanguage) -> None:
    session, select = _filled_container_session(mode)
    session.language = language
    first = select.options[0].key

    views: list[AnyView] = [
        container_views.InteractiveHubView(session),
        container_views.OptionsView(session, select.id),
        container_views.OptionsView(session, select.id, active_key=first, error="oops"),
        container_views.PlacementView(session, select.id),
        container_views.ItemConditionsView(session, select.id),
    ]
    if mode is SelectMode.STRINGS:
        views += [
            container_views.ItemActionsView(session, select.id, option_key=first),
            container_views.ItemConditionsView(session, select.id, option_key=select.options[1].key),
        ]
    for view in views:
        _assert_valid(view)


@pytest.mark.parametrize("mode", list(SelectMode))
async def test_every_embed_screen_of_a_dropdown_builds(mode: SelectMode) -> None:
    session = _embed_session()
    library, select = _library_with_select(mode)
    session.library = library
    session.active_item_id = select.id
    assert place_in_embed(session, select, "new_row") is None
    first = select.options[0].key

    views: list[AnyView] = [
        embed_views.InteractiveHubView(session),
        embed_views.OptionsView(session, select.id),
        embed_views.OptionsView(session, select.id, active_key=first, error="oops"),
        embed_views.PlacementView(session, select.id),
        embed_views.ItemConditionsView(session, select.id),
    ]
    if mode is SelectMode.STRINGS:
        views.append(embed_views.ItemActionsView(session, select.id, option_key=first))
    for view in views:
        _assert_valid(view)


async def test_an_empty_dropdown_has_screens_too() -> None:
    session = _container_session()
    select = session.library.new_draft(DraftKind.SELECT)
    session.active_item_id = select.id

    _assert_valid(container_views.InteractiveHubView(session))
    _assert_valid(container_views.OptionsView(session, select.id))


# ------------------------------------------------------------------ editing helpers


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.response.send_modal = AsyncMock()
    return interaction


async def test_deleting_the_message_comes_with_a_restriction_to_moderators() -> None:
    config = ItemConfig()
    after = AsyncMock()

    await open_action_editor(_interaction(), LANGUAGE, config, [], ActionType.DELETE_MESSAGE, None, after)

    assert config.actions == [Action(ActionType.DELETE_MESSAGE)]
    assert config.conditions == [Condition(ConditionType.PERMISSIONS, permissions=("manage_messages",))]
    after.assert_awaited_once()
    assert after.await_args_list[-1].args[1] is None
    assert validate_config(config) == []


async def test_deleting_the_message_keeps_a_restriction_the_user_chose() -> None:
    config = ItemConfig(conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(7,))])

    await open_action_editor(_interaction(), LANGUAGE, config, [], ActionType.DELETE_MESSAGE, None, AsyncMock())

    assert len(config.conditions) == 1
    inherited = [Condition(ConditionType.PERMISSIONS, permissions=("kick_members",))]
    other = ItemConfig()
    await open_action_editor(_interaction(), LANGUAGE, other, inherited, ActionType.DELETE_MESSAGE, None, AsyncMock())
    assert other.conditions == []  # the dropdown already restricts


async def test_deleting_the_message_twice_is_refused() -> None:
    config = ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)])
    after = AsyncMock()

    await open_action_editor(_interaction(), LANGUAGE, config, [], ActionType.DELETE_MESSAGE, None, after)

    assert len(config.actions) == 1 and "Duplicate" in after.await_args_list[-1].args[1]


async def test_role_and_message_actions_have_screens_of_their_own_instead_of_a_modal() -> None:
    for action_type in (*ROLE_ACTIONS, *MESSAGE_ACTIONS):
        with pytest.raises(ValueError, match="screen of its own"):
            await open_action_editor(_interaction(), LANGUAGE, ItemConfig(), [], action_type, None, AsyncMock())


async def test_a_restriction_the_item_needs_cannot_be_deleted() -> None:
    config = ItemConfig(
        actions=[Action(ActionType.DELETE_MESSAGE)],
        conditions=[
            Condition(ConditionType.PERMISSIONS, permissions=("manage_messages",)),
            Condition(ConditionType.COOLDOWN, amount=5),
        ],
    )

    refused = delete_condition(LANGUAGE, config, [], 0)
    allowed = delete_condition(LANGUAGE, config, [], 1)

    assert refused is not None and "Restriction Needed" in refused
    assert allowed is None
    assert [condition.type for condition in config.conditions] == [ConditionType.PERMISSIONS]


async def test_once_per_person_is_added_without_a_modal() -> None:
    config = ItemConfig()
    after = AsyncMock()
    interaction = _interaction()

    await open_condition_editor(interaction, LANGUAGE, config, [], ConditionType.ONCE_PER_USER, None, after)
    await open_condition_editor(interaction, LANGUAGE, config, [], ConditionType.ONCE_PER_USER, None, after)

    assert config.conditions == [Condition(ConditionType.ONCE_PER_USER)]
    assert after.await_args_list[0].args[1] is None and after.await_args_list[1].args[1] is not None
    interaction.response.send_modal.assert_not_awaited()


# ------------------------------------------------------------------ templates and messages


async def test_a_container_template_keeps_its_dropdown() -> None:
    session, select = _filled_container_session(SelectMode.STRINGS)
    data = [node_to_data(node, session.library) for node in session.components]

    fresh = _container_session()
    nodes, dropped = nodes_from_data(fresh, data)

    assert dropped == 0
    restored = next(draft for draft in fresh.library.ordered() if draft.is_select)
    assert [option.label for option in restored.options] == ["Red", "Blue"]
    assert restored.options[0].config.actions == select.options[0].config.actions
    assert any(node.kind is ComponentKind.ACTION_ROW and node.item_ids == [restored.id] for node in nodes)


async def test_a_dropdown_in_a_template_cannot_sit_next_to_a_text_or_share_a_row() -> None:
    select = _library_with_select()[1]
    button = ItemDraft(id=1, kind=DraftKind.BUTTON, label="b")
    data = [
        {"kind": "text_display", "content": "hello", "button": select.to_data()},
        {"kind": "action_row", "items": [button.to_data(), select.to_data()]},
    ]
    session = _container_session()

    nodes, dropped = nodes_from_data(session, data)  # type: ignore[arg-type]

    assert dropped == 2
    row = next(node for node in nodes if node.kind is ComponentKind.ACTION_ROW)
    assert len(row.item_ids) == 1 and all(not draft.is_select for draft in session.library.ordered())


async def test_the_sent_container_message_carries_the_dropdown() -> None:
    session, select = _filled_container_session(SelectMode.STRINGS)
    select.db_id = 55

    rendered = str(StaticLayoutView(final_items(session, non_empty_nodes(session.components))).to_components())

    assert "isel:55" in rendered and "Blue" in rendered


async def test_embed_templates_and_messages_keep_the_dropdown() -> None:
    session = _embed_session()
    library, select = _library_with_select()
    session.library = library
    place_in_embed(session, select, "new_row")
    select.db_id = 8

    view = build_view(session)
    assert view is not None and "isel:8" in str(view.to_components())

    fresh = _embed_session()
    assert restore_rows(fresh, rows_to_data(session)) == 0
    assert [draft.is_select for draft in fresh.library.ordered()] == [True]


def _menu_payload(custom_id: str) -> dict[str, object]:
    return {
        "type": 3,
        "custom_id": custom_id,
        "placeholder": "Pick",
        "min_values": 0,
        "max_values": 2,
        "options": [
            {"label": "Red", "value": "o1", "emoji": {"name": "🔴"}, "description": "warm"},
            {"label": "Blue", "value": "o5"},
        ],
    }


def _row_message(*children: dict[str, object]) -> discord.Message:
    payload = {
        "id": "1",
        "channel_id": "2",
        "author": {"id": "3", "username": "bot", "discriminator": "0", "avatar": None},
        "content": "hi",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
        "flags": 32768,
        "components": [{"type": 1, "id": 1, "components": list(children)}],
    }
    state = MagicMock(_get_guild=MagicMock(return_value=None))
    return discord.Message(state=state, channel=MagicMock(), data=payload)  # type: ignore[arg-type]


def _stored_select() -> InteractiveItemRecord:
    stored = SelectConfig(
        conditions=[Condition(ConditionType.ONCE_PER_USER)],
        options=[OptionConfig("o1", ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(3,))])), OptionConfig("o5")],
    )
    return InteractiveItemRecord(
        id=31, guild_id=1, creator_id=2, channel_id=3, message_id=1, kind="select", config_data=stored.to_data()
    )


async def test_a_dropdown_of_a_loaded_message_is_taken_over_with_its_behaviour() -> None:
    session = _container_session()
    row = _row_message(_menu_payload("isel:31")).components[0]

    node, dropped = _convert_component(session, row, nested=False, records={31: _stored_select()})

    assert dropped == 0 and node is not None
    select = session.library.get(node.item_ids[0])
    assert select is not None and select.is_select and select.db_id == 31
    assert (select.placeholder, select.min_values, select.max_values) == ("Pick", 0, 2)
    assert [(option.key, option.label) for option in select.options] == [("o1", "Red"), ("o5", "Blue")]
    assert select.options[0].config.actions == [Action(ActionType.ROLE_ADD, roles=(3,))]
    assert select.config.conditions == [Condition(ConditionType.ONCE_PER_USER)]
    assert select.next_option == 6  # keys of loaded options are never handed out again
    assert session.library.loaded_db_ids == {31}


async def test_a_dropdown_of_another_bot_or_server_is_not_taken_over() -> None:
    session = _embed_session()
    foreign = InteractiveItemRecord(
        id=31, guild_id=999, creator_id=2, channel_id=3, message_id=1, kind="select", config_data={}
    )
    message = _row_message(_menu_payload("isel:31"), _menu_payload("someone-elses"))

    import_rows(session, message, {31: foreign})

    assert session.button_rows == [] and session.library.items == {}

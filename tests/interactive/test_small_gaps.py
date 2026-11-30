import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, Role

from core.discord_api.limits import MAX_MESSAGE_CONTENT, MAX_SELECT_ITEMS
from features.misc.builder.interactive.draft import (
    DraftKind,
    InteractiveLibrary,
    ItemDraft,
    OptionDraft,
)
from features.misc.builder.interactive.editor.describe import (
    FORM_EMOJI,
    action_group_of,
    describe_action,
    describe_payload,
    draft_emoji,
)
from features.misc.builder.interactive.editor.ui import open_action_editor, open_condition_editor, scope_of
from features.misc.builder.interactive.messages import t
from features.misc.builder.interactive.models import (
    MAX_ACTIONS_PER_ITEM,
    MAX_CONDITIONS_PER_ITEM,
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
    ItemConfig,
    MessagePayload,
    PayloadKind,
    SelectConfig,
    validate_select_config,
)
from features.misc.builder.interactive.outgoing.payload import build_outgoing
from features.misc.builder.interactive.outgoing.template_text import embed_slots, fit_texts
from features.misc.builder.interactive.persistence import store
from features.misc.builder.interactive.persistence.imports import import_button, import_component
from features.misc.builder.interactive.persistence.store import Persisted, stored_ids
from features.misc.builder.interactive.roles import RolePlan, RoleProblem, apply_role_plan, role_problem
from features.misc.builder.interactive.upkeep.click_cleanup import can_delete
from tests.interactive.screen_support import LANGUAGE, make_interaction

# ------------------------------------------------------------------ roles


def _member_with(*, manage_roles: bool, owner: bool = False) -> MagicMock:
    member = MagicMock(spec=Member)
    member.id = 1
    member.guild_permissions = SimpleNamespace(manage_roles=manage_roles)
    guild: Any = SimpleNamespace(owner_id=1 if owner else 2)
    member.guild = guild
    return member


def test_a_bot_that_may_not_manage_roles_cannot_hand_any_out() -> None:
    role = MagicMock(spec=Role)
    role.is_default.return_value, role.managed = False, False

    assert (
        role_problem(role, _member_with(manage_roles=True), _member_with(manage_roles=False))
        is RoleProblem.BOT_MISSING_PERMISSION
    )


async def test_a_role_plan_is_carried_out_for_the_roles_that_still_exist() -> None:
    roles = {1: MagicMock(spec=Role), 2: MagicMock(spec=Role)}
    member = SimpleNamespace(guild=SimpleNamespace(get_role=roles.get), add_roles=AsyncMock(), remove_roles=AsyncMock())

    await apply_role_plan(member, RolePlan(add=(1, 99), remove=(2,), skipped=()), reason="test")  # type: ignore[arg-type]

    member.add_roles.assert_awaited_once_with(roles[1], reason="test")
    member.remove_roles.assert_awaited_once_with(roles[2], reason="test")


async def test_a_role_plan_that_changes_nothing_does_not_ask_discord() -> None:
    member = SimpleNamespace(
        guild=SimpleNamespace(get_role=lambda role_id: None), add_roles=AsyncMock(), remove_roles=AsyncMock()
    )

    await apply_role_plan(member, RolePlan(add=(1,), remove=(2,), skipped=()), reason="test")  # type: ignore[arg-type]

    member.add_roles.assert_not_awaited()
    member.remove_roles.assert_not_awaited()


# ------------------------------------------------------------------ the drafts


def test_the_role_of_an_option_is_stored_with_it() -> None:
    assert OptionDraft("o1", "Red", role_id=5).to_data()["role_id"] == 5
    assert "role_id" not in OptionDraft("o1", "Red").to_data()


@pytest.mark.parametrize("data", ["junk", None, {"label": ""}, {"label": "  "}, {"label": 5}, {}])
def test_an_option_without_a_usable_label_is_dropped(data: object) -> None:
    assert OptionDraft.from_data("o1", data) is None


def test_a_button_with_neither_a_label_nor_an_emoji_is_dropped() -> None:
    assert ItemDraft.from_data(1, {"kind": "button"}) is None
    assert ItemDraft.from_data(1, {"kind": "button", "label": "", "emoji": ""}) is None


@pytest.mark.parametrize("url", [None, 5, "not a url", "https://example.com/" + "a" * 600])
def test_a_link_button_without_a_usable_link_is_dropped(url: object) -> None:
    assert ItemDraft.from_data(1, {"kind": "link", "label": "Docs", "url": url}) is None
    assert ItemDraft.from_data(1, {"kind": "link", "label": "Docs", "url": "https://example.com"}) is not None


def test_a_dropdown_takes_no_more_options_than_discord_does() -> None:
    options = [{"label": f"Option {number}"} for number in range(MAX_SELECT_ITEMS + 5)]

    draft = ItemDraft.from_data(1, {"kind": "select", "options": options})

    assert draft is not None and len(draft.options) == MAX_SELECT_ITEMS


def test_removing_or_moving_what_is_not_there_changes_nothing() -> None:
    library = InteractiveLibrary()
    kept = library.new_draft(DraftKind.BUTTON, label="Kept")

    library.remove(404)
    assert library.move(404, 1) is False and library.swap(kept.id, 404) is False
    assert library.ordered() == [kept]


# ------------------------------------------------------------------ what is stored of the buttons


async def test_the_buttons_that_are_gone_from_a_message_are_forgotten_and_the_rest_is_attached_to_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attached, deleted = AsyncMock(), AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(store, "attach_items_to_message", attached)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(store, "delete_items", deleted)
    library = InteractiveLibrary()
    library.loaded_db_ids = {1, 2}

    await store.attach(library, Persisted(all_ids=[2, 3]), channel_id=7, message_id=55)

    attached.assert_awaited_once_with([2, 3], 7, 55)
    deleted.assert_awaited_once_with({1})
    assert library.loaded_db_ids == {2, 3}


def test_only_the_drafts_that_are_stored_have_a_database_id() -> None:
    library = InteractiveLibrary()
    stored = library.new_draft(DraftKind.BUTTON, label="Stored", db_id=9)
    library.new_draft(DraftKind.BUTTON, label="New")

    assert stored_ids(library.ordered()) == {stored.db_id}


# ------------------------------------------------------------------ messages


def _build(payload: MessagePayload):  # type: ignore[no-untyped-def]
    member = MagicMock(spec=Member)
    return build_outgoing(payload, member=member, guild=SimpleNamespace(name="Clank HQ"), channel=None)  # type: ignore[arg-type]


def test_an_embed_that_cannot_be_rebuilt_is_left_out_and_logged(caplog: pytest.LogCaptureFixture) -> None:
    payload = MessagePayload(
        "", PayloadKind.EMBED, "Broken", [{"title": "Fine"}, {"title": "Broken", "timestamp": "not a date"}]
    )

    with caplog.at_level(logging.WARNING, logger="discord"):
        message = _build(payload)

    assert message is not None and [embed.title for embed in message.embeds] == ["Fine"]
    assert "skipping an unrebuildable embed" in caplog.text


def test_a_text_that_grows_past_what_discord_takes_is_cut_with_an_ellipsis() -> None:
    message = _build(MessagePayload("x" * (MAX_MESSAGE_CONTENT + 500)))

    assert message is not None
    content = message.content or ""
    assert len(content) == MAX_MESSAGE_CONTENT and content.endswith("…")


# ------------------------------------------------------------------ the settings of conditions and dropdowns


def test_a_condition_that_is_none_is_dropped() -> None:
    assert Condition.from_data("junk") is None
    assert Condition.from_data({"type": "nonsense"}) is None
    assert Condition.from_data({"type": ConditionType.ONCE_PER_USER.value}) == Condition(ConditionType.ONCE_PER_USER)


def test_a_dropdown_config_that_is_none_is_an_empty_one() -> None:
    assert SelectConfig.from_data("junk") == SelectConfig()


def test_the_problems_of_the_restrictions_of_a_dropdown_are_those_of_the_dropdown() -> None:
    too_many = [Condition(ConditionType.ONCE_PER_USER)] * (MAX_CONDITIONS_PER_ITEM + 1)

    assert ConfigProblem.TOO_MANY_CONDITIONS in validate_select_config(SelectConfig(conditions=too_many))


# ------------------------------------------------------------------ the texts of templates


def test_what_is_not_shaped_like_an_embed_has_no_texts() -> None:
    assert embed_slots("junk") == [] and embed_slots(None) == []


def test_a_text_of_one_character_cannot_be_cut_any_further() -> None:
    assert fit_texts(["x" * 10, "y"], 5) == ["xxx…", "y"]


# ------------------------------------------------------------------ taking over what a message has


def _button(**fields: object) -> SimpleNamespace:
    return SimpleNamespace(**{"label": "Docs", "emoji": None, "url": "https://example.com", "custom_id": None, **fields})


def test_buttons_that_cannot_be_taken_over_are_left_out() -> None:
    library = InteractiveLibrary()

    assert import_button(library, 1, _button(label=None), {}) is None  # type: ignore[arg-type]  # neither a label nor an emoji
    assert import_button(library, 1, _button(emoji="x" * 200), {}) is None  # type: ignore[arg-type]  # an emoji that is no emoji
    assert library.items == {}


def test_anything_that_is_no_button_or_dropdown_is_left_out() -> None:
    assert import_component(InteractiveLibrary(), 1, SimpleNamespace(), {}) is None  # type: ignore[arg-type]


# ------------------------------------------------------------------ what a message may be deleted by


def test_a_message_that_is_not_known_counts_as_one_that_can_be_deleted() -> None:
    assert can_delete(SimpleNamespace(me=SimpleNamespace(id=1)), None) is True  # type: ignore[arg-type]


# ------------------------------------------------------------------ the editor


def test_a_form_has_its_own_emoji() -> None:
    assert draft_emoji(InteractiveLibrary().new_draft(DraftKind.FORM, label="Survey")) == FORM_EMOJI


def test_a_message_that_is_not_there_is_described_as_empty() -> None:
    assert describe_payload(LANGUAGE, None) == t(LANGUAGE, "editor.payload.empty")
    assert describe_payload(LANGUAGE, MessagePayload("")) == t(LANGUAGE, "editor.payload.empty")


def test_a_template_is_described_by_its_name() -> None:
    embed = MessagePayload("", PayloadKind.EMBED, "Wel`come", [{"title": "x"}])
    container = MessagePayload("", PayloadKind.CONTAINER, None, [{"kind": "text_display", "content": "x"}])

    assert describe_payload(LANGUAGE, embed) == t(LANGUAGE, "editor.payload.embed", name="Wel'come")
    assert describe_payload(LANGUAGE, container) == t(LANGUAGE, "editor.payload.container", name="?")


def test_deleting_the_message_is_described() -> None:
    assert describe_action(LANGUAGE, Action(ActionType.DELETE_MESSAGE)) == t(LANGUAGE, "editor.action.delete_message")


@pytest.mark.parametrize(
    ("action_type", "group"),
    [
        (ActionType.ROLE_ADD, "roles"),
        (ActionType.REPLY, "message"),
        (ActionType.DELETE_MESSAGE, "delete_message"),
        (ActionType.OPEN_FORM, "open_form"),
    ],
)
def test_every_action_belongs_to_a_group_of_the_dropdown(action_type: ActionType, group: str) -> None:
    assert action_group_of(action_type) == group


# ------------------------------------------------------------------ the limits of an item


def test_an_option_that_does_not_exist_has_no_scope() -> None:
    draft = InteractiveLibrary().new_draft(DraftKind.SELECT)

    assert scope_of(draft, "gone") is None
    assert scope_of(draft, None) == (draft.config, [])


async def test_an_item_that_has_all_the_actions_it_may_have_takes_no_more() -> None:
    config = ItemConfig(
        actions=[
            Action(ActionType.ROLE_ADD, roles=(1,)),
            Action(ActionType.ROLE_REMOVE, roles=(2,)),
            Action(ActionType.REPLY, payload=MessagePayload("a")),
            Action(ActionType.DM_USER, payload=MessagePayload("b")),
            Action(ActionType.SEND_CHANNEL, payload=MessagePayload("c"), channel_id=1),
        ]
    )
    assert len(config.actions) == MAX_ACTIONS_PER_ITEM
    after = AsyncMock()

    await open_action_editor(make_interaction(), LANGUAGE, config, [], ActionType.DELETE_MESSAGE, None, after)

    assert len(config.actions) == MAX_ACTIONS_PER_ITEM
    assert "5" in after.await_args_list[-1].args[1]


async def test_an_item_that_has_all_the_restrictions_it_may_have_takes_no_more() -> None:
    config = ItemConfig(
        conditions=[
            Condition(ConditionType.ACCOUNT_AGE, amount=1),
            Condition(ConditionType.MEMBER_AGE, amount=1),
            Condition(ConditionType.COOLDOWN, amount=1),
        ]
    )
    after, interaction = AsyncMock(), make_interaction()

    await open_condition_editor(interaction, LANGUAGE, config, [], ConditionType.ONCE_PER_USER, None, after)

    assert len(config.conditions) == MAX_CONDITIONS_PER_ITEM
    interaction.response.send_modal.assert_not_awaited()
    after.assert_awaited_once()

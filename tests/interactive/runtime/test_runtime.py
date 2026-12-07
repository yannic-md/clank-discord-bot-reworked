from types import SimpleNamespace
from typing import Any, NoReturn
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Forbidden, SelectOption
from discord.ui import Button, Select

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.conditions import CooldownTracker
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    FormConfig,
    ItemConfig,
    MessagePayload,
    OptionConfig,
    Question,
    SelectConfig,
    SelectMode,
)
from features.misc.builder.interactive.runtime import handlers as runtime
from features.misc.builder.interactive.runtime.executor import ExecutionResult
from tests.interactive.fakes import FakeRole, click_interaction

GUILD_ID = 1


def _interaction(*, guild_id: int = GUILD_ID, roles: list[FakeRole] | None = None) -> MagicMock:
    return click_interaction(guild_id, roles)


def _record(kind: str, data: dict[str, object], *, guild_id: int = GUILD_ID) -> InteractiveItemRecord:
    return InteractiveItemRecord(
        id=9, guild_id=guild_id, creator_id=2, channel_id=3, message_id=4, kind=kind, config_data=data
    )


# noinspection PyUnresolvedReferences
@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The few database calls the runtime makes, replaced by fakes that remember what happened."""
    state = SimpleNamespace(record=None, reserved=set(), released=[], executed=[], sorted_out=[], broken=False)

    async def get_item(_item_id: int) -> InteractiveItemRecord | None:
        return state.record

    async def reserve_use(item_id: int, key: str, user_id: int) -> bool:
        if (item_id, key, user_id) in state.reserved:
            return False
        state.reserved.add((item_id, key, user_id))
        return True

    async def release_use(item_id: int, key: str, user_id: int) -> None:
        state.released.append((item_id, key, user_id))
        state.reserved.discard((item_id, key, user_id))

    async def execute_actions(_click, actions, *, restricted, **_):
        state.executed.append((list(actions), restricted))
        return ExecutionResult(text="ran", broken=state.broken)

    async def drop_impossible_actions(guild: object, item_id: int, message: object) -> bool:
        state.sorted_out.append((guild, item_id, message))
        return True

    async def get_language(_interaction: object) -> SupportedLanguage:
        return SupportedLanguage.ENGLISH

    monkeypatch.setattr(runtime, "drop_impossible_actions", drop_impossible_actions)
    monkeypatch.setattr(runtime, "get_item", get_item)
    monkeypatch.setattr(runtime, "reserve_use", reserve_use)
    monkeypatch.setattr(runtime, "release_use", release_use)
    monkeypatch.setattr(runtime, "execute_actions", execute_actions)
    monkeypatch.setattr(runtime, "get_language", get_language)
    monkeypatch.setattr(runtime, "cooldowns", CooldownTracker())
    return state


def _texts(interaction: MagicMock) -> str:
    return "\n".join(call.args[0] for call in interaction.followup.send.await_args_list if call.args)


async def test_a_button_runs_its_actions(database: SimpleNamespace) -> None:
    actions = [Action(ActionType.ROLE_ADD, roles=(1,))]
    database.record = _record("button", ItemConfig(actions=actions).to_data())
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    assert database.executed == [(actions, False)]
    assert _texts(interaction) == "ran"


async def test_a_missing_or_foreign_item_is_reported(database: SimpleNamespace) -> None:
    interaction = _interaction()
    await runtime.handle_click(interaction, 9)  # no record at all
    assert "isn't set up any more" in interaction.response.send_message.await_args_list[-1].args[0]

    database.record = _record("button", {}, guild_id=999)  # an item of another server
    interaction = _interaction()
    await runtime.handle_click(interaction, 9)
    interaction.response.send_message.assert_awaited_once()
    assert database.executed == []

    database.record = _record("select", {})  # a dropdown is not a button
    interaction = _interaction()
    await runtime.handle_click(interaction, 9)
    interaction.response.send_message.assert_awaited_once()
    assert database.executed == []


async def test_a_failed_restriction_runs_nothing_and_says_why(database: SimpleNamespace) -> None:
    conditions = [Condition(ConditionType.ROLE_REQUIRED, roles=(77,))]
    database.record = _record(
        "button", ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(1,))], conditions=conditions).to_data()
    )
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    assert database.executed == []
    assert "<@&77>" in _texts(interaction)


async def test_once_per_person_is_counted_and_given_back_when_the_actions_fail(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.ROLE_ADD, roles=(1,))], conditions=[Condition(ConditionType.ONCE_PER_USER)]
    )
    database.record = _record("button", config.to_data())

    first = _interaction()
    await runtime.handle_click(first, 9)
    second = _interaction()
    await runtime.handle_click(second, 9)
    assert len(database.executed) == 1
    assert "once per person" in _texts(second)

    database.reserved.clear()

    async def failing(*_: object, **__: object) -> NoReturn:
        raise RuntimeError("boom")

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", failing)
    with pytest.raises(RuntimeError):
        await runtime.handle_click(_interaction(), 9)
    assert database.released == [(9, "", 5)]  # nothing happened for the user, so the use is given back


async def test_a_cooldown_blocks_the_next_use(database: SimpleNamespace) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.ROLE_ADD, roles=(1,))], conditions=[Condition(ConditionType.COOLDOWN, amount=30)]
    )
    database.record = _record("button", config.to_data())

    await runtime.handle_click(_interaction(), 9)
    blocked = _interaction()
    await runtime.handle_click(blocked, 9)

    assert len(database.executed) == 1
    assert "Slow Down" in _texts(blocked)


async def test_only_chosen_people_may_delete_the_message(database: SimpleNamespace) -> None:
    open_to_all = ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)])
    restricted = ItemConfig(
        actions=[Action(ActionType.DELETE_MESSAGE)],
        conditions=[Condition(ConditionType.PERMISSIONS, permissions=("manage_messages",))],
    )
    for config, expected in ((open_to_all, False), (restricted, True)):
        database.record = _record("button", config.to_data())
        database.executed.clear()
        interaction = _interaction()
        interaction.user.guild_permissions = SimpleNamespace(manage_messages=True)

        await runtime.handle_click(interaction, 9)

        assert [flag for _, flag in database.executed] == [expected]


def _select(mode: SelectMode = SelectMode.STRINGS) -> dict[str, object]:
    first = OptionConfig("o1", ItemConfig(actions=[Action(ActionType.REPLY, payload=MessagePayload("one"))]))
    second = OptionConfig(
        "o2",
        ItemConfig(
            actions=[Action(ActionType.ROLE_ADD, roles=(2,))],
            conditions=[Condition(ConditionType.ONCE_PER_USER)],
        ),
    )
    if mode is SelectMode.ROLES:
        first, second = OptionConfig("o1", role_id=10), OptionConfig("o2", role_id=11)
    return SelectConfig(mode=mode, options=[first, second]).to_data()


async def test_every_selected_option_runs_on_its_own(database: SimpleNamespace) -> None:
    database.record = _record("select", _select())
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o1", "o2", "o1"])

    assert [actions[0].type for actions, _ in database.executed] == [ActionType.REPLY, ActionType.ROLE_ADD]
    assert database.reserved == {(9, "o2", 5)}  # "once per person" is counted per option
    interaction.response.defer.assert_awaited_once()


async def test_an_option_that_is_gone_is_reported(database: SimpleNamespace) -> None:
    database.record = _record("select", _select())
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o99"])

    assert database.executed == []
    assert "isn't set up any more" in _texts(interaction)


async def test_the_restrictions_of_the_dropdown_hold_for_every_option(database: SimpleNamespace) -> None:
    data = _select()
    data["conditions"] = [Condition(ConditionType.ROLE_REQUIRED, roles=(77,)).to_data()]
    database.record = _record("select", data)
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o1", "o2"])

    assert database.executed == []
    assert _texts(interaction).count("<@&77>") == 2


async def test_a_role_dropdown_syncs_the_roles(database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    database.record = _record("select", _select(SelectMode.ROLES))
    calls: list[tuple[list[int], list[int]]] = []

    async def role_menu(_click, menu, selected, **_):
        calls.append((list(menu), list(selected)))
        return ExecutionResult(text="synced")

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_role_menu", role_menu)
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o2"])
    await runtime.handle_select(_interaction(), 9, [])

    assert calls == [([10, 11], [11]), ([10, 11], [])]
    assert database.executed == []
    assert _texts(interaction) == "synced"


async def test_an_option_of_a_role_dropdown_without_a_role_is_left_out(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    damaged = SelectConfig(
        mode=SelectMode.ROLES, options=[OptionConfig("o1", role_id=10), OptionConfig("o2"), OptionConfig("o3", role_id=12)]
    )
    database.record = _record("select", damaged.to_data())
    calls: list[tuple[list[int], list[int]]] = []

    async def role_menu(_click, menu, selected, **_):
        calls.append((list(menu), list(selected)))
        return ExecutionResult(text="synced")

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_role_menu", role_menu)

    await runtime.handle_select(_interaction(), 9, ["o2", "o3"])

    assert calls == [([10, 12], [12])]  # the option without a role is neither on the menu nor selected


async def test_a_dropdown_left_empty_says_that_nothing_ran(database: SimpleNamespace) -> None:
    database.record = _record("select", _select())
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, [])

    assert database.executed == []
    assert "Nothing selected" in _texts(interaction) and "Done" not in _texts(interaction)


async def test_nothing_is_said_when_a_reply_already_answered(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.record = _record(
        "button", ItemConfig(actions=[Action(ActionType.REPLY, payload=MessagePayload("hi"))]).to_data()
    )

    async def replying(*_: object, **__: object) -> ExecutionResult:
        return ExecutionResult(text="", replied=True)

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", replying)
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    interaction.followup.send.assert_not_awaited()


async def test_the_pattern_of_the_dynamic_items_matches_only_their_own_ids() -> None:
    button, select = runtime.InteractiveButton, runtime.InteractiveSelect

    assert button.__discord_ui_compiled_template__.fullmatch("ibtn:42")
    assert not button.__discord_ui_compiled_template__.fullmatch("isel:42")
    assert select.__discord_ui_compiled_template__.fullmatch("isel:42")
    assert not select.__discord_ui_compiled_template__.fullmatch("ibtn:42")


# ------------------------------------------------------------------ a click that runs into an action that is at fault


def _role_button() -> InteractiveItemRecord:
    return _record("button", ItemConfig(actions=[Action(ActionType.ROLE_ADD, roles=(1,))]).to_data())


async def test_a_click_that_ran_into_a_faulty_action_has_the_item_looked_at(database: SimpleNamespace) -> None:
    database.record = _role_button()
    database.broken = True
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    assert database.sorted_out == [(interaction.guild, 9, interaction.message)]
    assert _texts(interaction) == "ran"  # the person who clicked got their answer all the same


async def test_a_click_that_went_well_leaves_the_item_alone(database: SimpleNamespace) -> None:
    database.record = _role_button()

    await runtime.handle_click(_interaction(), 9)

    assert database.sorted_out == []


async def test_the_person_who_clicked_is_answered_before_the_item_is_looked_at(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.record = _role_button()
    database.broken = True
    interaction = _interaction()
    answered_before: list[int] = []

    async def look_at(_guild: object, _item_id: int, _message: object) -> bool:
        answered_before.append(interaction.followup.send.await_count)
        return True

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "drop_impossible_actions", look_at)

    await runtime.handle_click(interaction, 9)

    assert answered_before == [1]


async def test_a_bot_that_lost_the_right_to_hand_out_roles_has_the_item_looked_at(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    database.record = _role_button()

    async def refused(*_: object, **__: object) -> NoReturn:
        raise Forbidden(MagicMock(status=403, reason=""), "Missing Permissions")

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", refused)
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    assert database.sorted_out == [(interaction.guild, 9, interaction.message)]
    assert "permission" in _texts(interaction).lower()


async def test_a_dropdown_is_looked_at_once_however_many_of_its_options_ran_into_a_fault(database: SimpleNamespace) -> None:
    database.record = _record("select", _select())
    database.broken = True
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o1", "o2"])

    assert len(database.executed) == 2
    assert database.sorted_out == [(interaction.guild, 9, interaction.message)]


async def test_nothing_is_looked_at_while_no_option_ran(database: SimpleNamespace) -> None:
    database.record = _record("select", _select())
    database.broken = True

    await runtime.handle_select(_interaction(), 9, [])

    assert database.sorted_out == []


# ------------------------------------------------------------------ the edges of the runtime


async def test_a_use_that_was_counted_is_given_back_when_the_bot_may_not_hand_out_the_role(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.ROLE_ADD, roles=(1,))], conditions=[Condition(ConditionType.ONCE_PER_USER)]
    )
    database.record = _record("button", config.to_data())

    async def refused(*_: object, **__: object) -> NoReturn:
        raise Forbidden(MagicMock(status=403, reason=""), "Missing Permissions")

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", refused)

    await runtime.handle_click(_interaction(), 9)

    assert database.released == [(9, "", 5)] and database.reserved == set()


async def test_a_use_that_was_counted_is_given_back_when_no_action_took_effect(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=404)],
        conditions=[Condition(ConditionType.ONCE_PER_USER)],
    )
    database.record = _record("button", config.to_data())

    async def nothing_happened(*_: object, **__: object) -> ExecutionResult:
        return ExecutionResult(text="The channel is gone", broken=True, acted=False)

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", nothing_happened)
    first, second = _interaction(), _interaction()

    await runtime.handle_click(first, 9)
    await runtime.handle_click(second, 9)

    assert database.released == [(9, "", 5), (9, "", 5)] and database.reserved == set()
    assert "once per person" not in _texts(second)  # the person can try again - the use was never spent


async def test_a_use_that_took_effect_stays_counted(database: SimpleNamespace) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.ROLE_ADD, roles=(1,))], conditions=[Condition(ConditionType.ONCE_PER_USER)]
    )
    database.record = _record("button", config.to_data())

    await runtime.handle_click(_interaction(), 9)

    assert database.released == [] and database.reserved == {(9, "", 5)}


async def test_a_cooldown_does_not_start_when_no_action_took_effect(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = ItemConfig(
        actions=[Action(ActionType.REPLY, payload=MessagePayload("hi"))],
        conditions=[Condition(ConditionType.COOLDOWN, amount=60)],
    )
    database.record = _record("button", config.to_data())
    results = iter([ExecutionResult(text="nothing", acted=False), ExecutionResult(text="done")])

    async def one_after_the_other(*_: object, **__: object) -> ExecutionResult:
        return next(results)

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "execute_actions", one_after_the_other)
    nothing, done, too_soon = _interaction(), _interaction(), _interaction()

    await runtime.handle_click(nothing, 9)  # nothing happened: no cooldown
    await runtime.handle_click(done, 9)  # runs, and starts the cooldown
    await runtime.handle_click(too_soon, 9)  # now the cooldown holds

    assert "done" in _texts(done)
    assert "done" not in _texts(too_soon) and _texts(too_soon)


async def test_nothing_is_done_for_a_use_outside_of_a_server(database: SimpleNamespace) -> None:
    database.record = _role_button()
    outside = _interaction()
    outside.guild = None

    await runtime.handle_click(outside, 9)
    await runtime.handle_select(outside, 9, ["o1"])

    outside.response.defer.assert_not_awaited()
    outside.response.send_message.assert_not_awaited()
    assert database.executed == []


async def test_a_dropdown_that_is_gone_or_foreign_is_reported(database: SimpleNamespace) -> None:
    interaction = _interaction()
    await runtime.handle_select(interaction, 9, ["o1"])  # no record at all
    assert "isn't set up any more" in interaction.response.send_message.await_args_list[-1].args[0]

    database.record = _record("select", _select(), guild_id=999)  # a dropdown of another server
    interaction = _interaction()
    await runtime.handle_select(interaction, 9, ["o1"])
    interaction.response.send_message.assert_awaited_once()
    assert database.executed == []


async def test_a_cooldown_of_a_button_that_opens_a_form_starts_when_the_form_is_opened(
    database: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    form = InteractiveItemRecord(
        id=10,
        guild_id=GUILD_ID,
        creator_id=2,
        channel_id=3,
        message_id=4,
        kind="form",
        config_data=FormConfig("Survey", [Question("Name?")]).to_data(),
    )
    button = _record(
        "button",
        ItemConfig(
            actions=[Action(ActionType.OPEN_FORM, form_id=10)], conditions=[Condition(ConditionType.COOLDOWN, amount=30)]
        ).to_data(),
    )

    async def get_item(item_id: int) -> InteractiveItemRecord:
        return form if item_id == 10 else button

    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "get_item", get_item)
    first, second = _interaction(), _interaction()
    first.response.send_modal = second.response.send_modal = AsyncMock()

    await runtime.handle_click(first, 9)
    await runtime.handle_click(second, 9)

    first.response.send_modal.assert_awaited_once()
    assert isinstance(first.response.send_modal.await_args_list[-1].args[0], runtime.FormModal)
    assert "Slow Down" in second.response.send_message.await_args_list[-1].args[0]  # the second try came too soon


# ------------------------------------------------------------------ the buttons and dropdowns as discord.py rebuilds them


@pytest.fixture
def central_handler(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    handler = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(runtime, "error_handler", handler)
    return handler


async def test_a_button_is_rebuilt_from_the_one_that_was_clicked() -> None:
    clicked: Button[Any] = Button(label="Gamer", emoji="🎮", style=ButtonStyle.success, disabled=True, custom_id="ibtn:9")

    rebuilt = await runtime.InteractiveButton.from_custom_id(_interaction(), clicked, {"item_id": "9"})  # type: ignore[arg-type]

    assert rebuilt.item_id == 9
    assert (rebuilt.item.label, str(rebuilt.item.emoji), rebuilt.item.style, rebuilt.item.disabled) == (
        "Gamer",
        "🎮",
        ButtonStyle.success,
        True,
    )


async def test_a_click_runs_the_item_and_hands_unexpected_errors_to_the_central_handler(
    monkeypatch: pytest.MonkeyPatch, central_handler: AsyncMock
) -> None:
    handle = AsyncMock()
    monkeypatch.setattr(runtime, "handle_click", handle)
    button, interaction = runtime.InteractiveButton(9, label="Go"), _interaction()

    await button.callback(interaction)
    handle.assert_awaited_once_with(interaction, 9)
    central_handler.assert_not_awaited()

    handle.side_effect = RuntimeError("boom")
    await button.callback(interaction)
    central_handler.assert_awaited_once()
    assert isinstance(central_handler.await_args_list[-1].args[1], RuntimeError)


async def test_a_dropdown_is_rebuilt_from_the_one_that_was_used() -> None:
    used: Select[Any] = Select(
        options=[SelectOption(label="Red", value="o1")], placeholder="Pick", min_values=0, max_values=1, custom_id="isel:9"
    )

    rebuilt = await runtime.InteractiveSelect.from_custom_id(_interaction(), used, {"item_id": "9"})  # type: ignore[arg-type]

    assert rebuilt.item_id == 9
    assert [option.value for option in rebuilt.item.options] == ["o1"]
    assert (rebuilt.item.placeholder, rebuilt.item.min_values, rebuilt.item.max_values) == ("Pick", 0, 1)


@pytest.mark.parametrize(
    ("data", "values"),
    [
        ({"values": ["o1", 5, "o2"]}, ["o1", "o2"]),  # whatever is no text is left out
        ({"values": "o1"}, []),  # not a list at all
        ({}, []),
        (None, []),
    ],
)
async def test_a_dropdown_runs_the_item_with_the_chosen_values(
    monkeypatch: pytest.MonkeyPatch, data: dict[str, object] | None, values: list[str]
) -> None:
    handle = AsyncMock()
    monkeypatch.setattr(runtime, "handle_select", handle)
    interaction = _interaction()
    interaction.data = data

    await runtime.InteractiveSelect(9, options=[SelectOption(label="Red", value="o1")]).callback(interaction)

    handle.assert_awaited_once_with(interaction, 9, values)


async def test_a_dropdown_hands_unexpected_errors_to_the_central_handler(
    monkeypatch: pytest.MonkeyPatch, central_handler: AsyncMock
) -> None:
    monkeypatch.setattr(runtime, "handle_select", AsyncMock(side_effect=RuntimeError("boom")))
    interaction = _interaction()
    interaction.data = {"values": ["o1"]}

    await runtime.InteractiveSelect(9, options=[SelectOption(label="Red", value="o1")]).callback(interaction)

    central_handler.assert_awaited_once()

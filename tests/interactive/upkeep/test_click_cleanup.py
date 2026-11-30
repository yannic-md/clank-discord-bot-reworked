import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import ClientException, Forbidden, HTTPException, NotFound
from sqlalchemy.exc import OperationalError

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    FormConfig,
    ItemConfig,
    ItemKind,
    MessagePayload,
    OptionConfig,
    Question,
    SelectConfig,
)
from features.misc.builder.interactive.upkeep import click_cleanup
from features.misc.builder.interactive.upkeep.click_cleanup import can_delete, drop_impossible_actions, gather_possibilities

BOT_ID = 42
GUILD_ID = 1
HELLO = MessagePayload("Hello")


def _response(status: int) -> SimpleNamespace:
    return SimpleNamespace(status=status, reason="reason")


def _role(*, manageable: bool = True) -> SimpleNamespace:
    """A role of the server - one the bot can hand out, or one it cannot."""
    return SimpleNamespace(manageable=manageable)


def _channel(*, postable: bool = True) -> MagicMock:
    """A channel of the server - one the bot can write in, or one it cannot."""
    channel = MagicMock(spec=discord.TextChannel)
    channel.postable = postable
    return channel


def _guild(
    *,
    roles: dict[int, SimpleNamespace] | None = None,
    cached: dict[Any, Any] | None = None,
    fetched: dict[Any, Any] | None = None,
) -> SimpleNamespace:
    """A server with these roles, whose bot knows the `cached` channels and gets the `fetched` ones from Discord."""

    async def fetch_channel(channel_id: int) -> MagicMock:
        found = (fetched or {}).get(channel_id)
        if isinstance(found, Exception):
            raise found
        if found is None:
            raise NotFound(_response(404), "Unknown Channel")
        return found

    return SimpleNamespace(
        id=GUILD_ID,
        me=SimpleNamespace(id=BOT_ID),
        get_role=lambda role_id: (roles or {}).get(role_id),
        get_channel_or_thread=lambda channel_id: (cached or {}).get(channel_id),
        fetch_channel=AsyncMock(side_effect=fetch_channel),
    )


def _item(
    item_id: int, config: ItemConfig | FormConfig | SelectConfig, *, guild_id: int = GUILD_ID
) -> InteractiveItemRecord:
    """A stored item sitting on a message."""
    if isinstance(config, FormConfig):
        kind = ItemKind.FORM
    elif isinstance(config, SelectConfig):
        kind = ItemKind.SELECT
    else:
        kind = ItemKind.BUTTON
    return InteractiveItemRecord(item_id, guild_id, 7, 10, 100, kind.value, config.to_data())


def _button(*actions: Action) -> ItemConfig:
    return ItemConfig(actions=list(actions))


def _message(*, author_id: int, may_delete: bool) -> MagicMock:
    """A message of this author, in a channel where the bot may delete messages - or may not."""
    message: Any = MagicMock(spec=discord.Message)
    message.author = SimpleNamespace(id=author_id)
    message.channel = MagicMock(spec=discord.TextChannel)
    message.channel.permissions_for = MagicMock(return_value=SimpleNamespace(manage_messages=may_delete))
    return message


# noinspection PyUnresolvedReferences
@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database: the one item the click ran into, the forms that exist - and every write recorded."""
    database = SimpleNamespace(
        item=AsyncMock(return_value=None), items=AsyncMock(return_value=[]), update_config=AsyncMock()
    )
    monkeypatch.setattr(click_cleanup, "get_item", database.item)
    monkeypatch.setattr(click_cleanup, "get_items", database.items)
    monkeypatch.setattr(click_cleanup, "update_item_config", database.update_config)
    # what the bot can do is told by the fakes themselves: a role the bot can hand out, a channel it can write in
    monkeypatch.setattr(click_cleanup, "bot_can_manage", lambda role, _me: role.manageable)
    monkeypatch.setattr(click_cleanup, "can_post_in", lambda channel, _me: channel.postable)
    return database


def _written(stored: SimpleNamespace) -> dict[str, object]:
    """The config that was written back."""
    stored.update_config.assert_awaited_once()
    return stored.update_config.await_args_list[-1].args[1]


def _actions_of(data: dict[str, object]) -> list[dict[str, object]]:
    return data["actions"]  # type: ignore[return-value]


# ------------------------------------------------------------------ what is gathered about the server


async def test_the_roles_the_actions_mention_are_told_apart_by_whether_the_bot_can_hand_them_out(
    stored: SimpleNamespace,
) -> None:
    guild = _guild(roles={1: _role(), 2: _role(manageable=False)})
    item = ("button", _button(Action(ActionType.ROLE_ADD, roles=(1, 2, 3))).to_data())

    facts = await gather_possibilities(guild, [item])  # type: ignore[arg-type]

    assert dict(facts.roles) == {1: True, 2: False}  # 3 was deleted: it is not listed


async def test_the_channels_the_actions_write_to_are_told_apart_by_whether_the_bot_can_write_in_them(
    stored: SimpleNamespace,
) -> None:
    to = lambda channel_id: Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=channel_id)  # noqa: E731
    guild = _guild(
        cached={10: _channel(), 11: _channel(postable=False)},
        fetched={12: _channel(), 13: NotFound(_response(404), "gone"), 14: Forbidden(_response(403), "no access")},
    )
    item = ("button", _button(to(10), to(11), to(12), to(13), to(14)).to_data())

    facts = await gather_possibilities(guild, [item])  # type: ignore[arg-type]

    assert dict(facts.channels) == {10: True, 11: False, 12: True}  # 13 is gone, 14 is hidden from the bot
    assert not facts.unsure_channels


async def test_a_channel_that_could_not_be_asked_for_is_not_judged(stored: SimpleNamespace) -> None:
    guild = _guild(fetched={10: HTTPException(_response(503), "Service Unavailable")})
    action = Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=10)

    facts = await gather_possibilities(guild, [("button", _button(action).to_data())])  # type: ignore[arg-type]

    assert dict(facts.channels) == {} and set(facts.unsure_channels) == {10}


async def test_only_the_forms_that_exist_and_can_be_opened_are_listed(stored: SimpleNamespace) -> None:
    def form(item_id: int, config: FormConfig | ItemConfig, *, guild_id: int = GUILD_ID) -> InteractiveItemRecord:
        return _item(item_id, config, guild_id=guild_id)

    stored.items.return_value = [
        form(20, FormConfig(title="ok", questions=[Question("Name?")])),
        form(21, FormConfig(title="no questions")),
        form(22, FormConfig(title="other server", questions=[Question("Name?")]), guild_id=99),
        form(23, _button()),  # no form at all
    ]
    actions = [Action(ActionType.OPEN_FORM, form_id=form_id) for form_id in (20, 21, 22, 23, 24)]

    facts = await gather_possibilities(_guild(), [("button", _button(*actions).to_data())])  # type: ignore[arg-type]

    assert set(facts.forms) == {20}
    stored.items.assert_awaited_once_with({20, 21, 22, 23, 24})


async def test_nothing_is_asked_for_that_no_action_refers_to(stored: SimpleNamespace) -> None:
    guild = _guild()

    facts = await gather_possibilities(guild, [("button", _button(Action(ActionType.REPLY, payload=HELLO)).to_data())])  # type: ignore[arg-type]

    assert not facts.roles and not facts.channels and not facts.forms
    guild.fetch_channel.assert_not_awaited()


# ------------------------------------------------------------------ can the bot delete the message


def test_the_bot_deletes_its_own_messages_and_those_of_others_with_the_right_to() -> None:
    guild = _guild()

    assert can_delete(guild, _message(author_id=BOT_ID, may_delete=False))  # type: ignore[arg-type]
    assert can_delete(guild, _message(author_id=99, may_delete=True))  # type: ignore[arg-type]
    assert not can_delete(guild, _message(author_id=99, may_delete=False))  # type: ignore[arg-type]


def test_a_message_that_is_not_known_counts_as_deletable() -> None:
    assert can_delete(_guild(), None)  # type: ignore[arg-type]


def test_a_thread_whose_channel_is_not_known_counts_as_deletable() -> None:
    message = _message(author_id=99, may_delete=False)
    message.channel = MagicMock(spec=discord.Thread)
    message.channel.permissions_for.side_effect = ClientException("parent unknown")

    assert can_delete(_guild(), message)  # type: ignore[arg-type]  # nothing says the bot cannot


def test_a_message_in_a_channel_that_is_no_channel_of_the_server_counts_as_deletable() -> None:
    message = _message(author_id=99, may_delete=False)
    message.channel = SimpleNamespace()  # a private conversation, say: there is nothing to check

    assert can_delete(_guild(), message)  # type: ignore[arg-type]


# ------------------------------------------------------------------ what is written back


async def test_a_deleted_role_is_taken_out_of_the_action_that_handed_it_out(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.ROLE_ADD, roles=(20, 21))))

    sorted_out = await drop_impossible_actions(_guild(roles={20: _role()}), 5, None)  # type: ignore[arg-type]

    assert sorted_out
    assert _actions_of(_written(stored))[0]["roles"] == [20]
    assert stored.update_config.await_args_list[-1].args[0] == 5


async def test_a_role_action_the_bot_can_do_nothing_with_any_more_is_sorted_out(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(
        5, _button(Action(ActionType.ROLE_ADD, roles=(20,)), Action(ActionType.ROLE_REMOVE, roles=(21,)))
    )

    await drop_impossible_actions(_guild(roles={20: _role(manageable=False), 21: _role()}), 5, None)  # type: ignore[arg-type]

    assert [action["type"] for action in _actions_of(_written(stored))] == ["role_remove"]


async def test_a_role_the_bot_cannot_hand_out_stays_in_an_action_while_another_role_of_it_works(
    stored: SimpleNamespace,
) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.ROLE_ADD, roles=(20, 21))))

    sorted_out = await drop_impossible_actions(_guild(roles={20: _role(manageable=False), 21: _role()}), 5, None)  # type: ignore[arg-type]

    assert not sorted_out
    stored.update_config.assert_not_awaited()  # it may work again once the bot is moved above the role


@pytest.mark.parametrize(("channel_id", "sorted_out"), [(30, True), (31, True), (32, False)], ids=["gone", "closed", "fine"])
async def test_an_action_to_a_channel_that_is_gone_or_closed_to_the_bot_is_sorted_out(
    stored: SimpleNamespace, channel_id: int, sorted_out: bool
) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=channel_id)))
    guild = _guild(cached={31: _channel(postable=False), 32: _channel()})

    assert await drop_impossible_actions(guild, 5, None) is sorted_out  # type: ignore[arg-type]

    if sorted_out:
        assert _actions_of(_written(stored)) == []
    else:
        stored.update_config.assert_not_awaited()


async def test_an_action_to_a_channel_that_could_not_be_asked_for_is_left_alone(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.SEND_CHANNEL, payload=HELLO, channel_id=30)))
    guild = _guild(fetched={30: HTTPException(_response(503), "Service Unavailable")})

    await drop_impossible_actions(guild, 5, None)  # type: ignore[arg-type]

    stored.update_config.assert_not_awaited()


async def test_the_action_that_opens_a_form_is_sorted_out_once_the_form_is_gone(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.OPEN_FORM, form_id=8)))
    stored.items.return_value = []

    await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    assert _actions_of(_written(stored)) == []


async def test_the_action_that_opens_a_form_stays_while_the_form_can_be_opened(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.OPEN_FORM, form_id=8)))
    stored.items.return_value = [_item(8, FormConfig(title="Apply", questions=[Question("Name?")]))]

    await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    stored.update_config.assert_not_awaited()


async def test_the_actions_of_a_form_are_sorted_out_and_its_questions_stay(stored: SimpleNamespace) -> None:
    form = FormConfig(title="Apply", questions=[Question("Name?")], actions=[Action(ActionType.ROLE_ADD, roles=(21,))])
    stored.item.return_value = _item(5, form)

    await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]  # the role 21 does not exist

    written = FormConfig.from_data(_written(stored))
    assert written.actions == [] and [question.label for question in written.questions] == ["Name?"]


async def test_the_actions_of_the_options_of_a_dropdown_are_sorted_out_on_their_own(stored: SimpleNamespace) -> None:
    select = SelectConfig(
        options=[
            OptionConfig("a", _button(Action(ActionType.ROLE_ADD, roles=(21,)))),  # the role does not exist
            OptionConfig("b", _button(Action(ActionType.REPLY, payload=HELLO))),
        ]
    )
    stored.item.return_value = _item(5, select)

    await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    options = SelectConfig.from_data(_written(stored)).options
    assert [(option.key, len(option.config.actions)) for option in options] == [("a", 0), ("b", 1)]


async def test_the_message_decides_whether_the_bot_can_delete_it(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.DELETE_MESSAGE)))
    guild = _guild()

    await drop_impossible_actions(guild, 5, _message(author_id=BOT_ID, may_delete=False))  # type: ignore[arg-type]
    stored.update_config.assert_not_awaited()  # its own message
    await drop_impossible_actions(guild, 5, None)  # type: ignore[arg-type]
    stored.update_config.assert_not_awaited()  # not known: nothing says it cannot
    await drop_impossible_actions(guild, 5, _message(author_id=99, may_delete=False))  # type: ignore[arg-type]

    assert _actions_of(_written(stored)) == []


async def test_an_item_whose_actions_all_work_is_not_written_again(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(
        5, _button(Action(ActionType.REPLY, payload=HELLO), Action(ActionType.ROLE_ADD, roles=(20,)))
    )

    sorted_out = await drop_impossible_actions(_guild(roles={20: _role()}), 5, None)  # type: ignore[arg-type]

    assert not sorted_out
    stored.update_config.assert_not_awaited()


async def test_the_item_is_read_again_so_that_a_change_made_meanwhile_counts(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.ROLE_ADD, roles=(21,))))

    await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    stored.item.assert_awaited_once_with(5)


async def test_an_item_that_is_gone_or_of_another_server_is_not_touched(stored: SimpleNamespace) -> None:
    for record in (None, _item(5, _button(Action(ActionType.ROLE_ADD, roles=(21,))), guild_id=99)):
        stored.item.return_value = record

        assert not await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    stored.update_config.assert_not_awaited()


async def test_a_bot_that_cannot_find_itself_in_the_server_judges_nothing(stored: SimpleNamespace) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.ROLE_ADD, roles=(21,))))
    guild = _guild()
    guild.me = None

    assert not await drop_impossible_actions(guild, 5, None)  # type: ignore[arg-type]
    stored.update_config.assert_not_awaited()


async def test_a_database_that_fails_is_only_logged(stored: SimpleNamespace, caplog: pytest.LogCaptureFixture) -> None:
    stored.item.return_value = _item(5, _button(Action(ActionType.ROLE_ADD, roles=(21,))))
    stored.update_config.side_effect = OperationalError("UPDATE", {}, Exception("gone away"))

    with caplog.at_level(logging.WARNING, logger="discord"):
        sorted_out = await drop_impossible_actions(_guild(), 5, None)  # type: ignore[arg-type]

    assert not sorted_out  # nothing raised: the person who clicked has been answered already
    assert "Could not sort out the actions of interactive item 5" in caplog.text


async def test_the_log_says_what_was_sorted_out(stored: SimpleNamespace, caplog: pytest.LogCaptureFixture) -> None:
    stored.item.return_value = _item(
        5, _button(Action(ActionType.ROLE_ADD, roles=(20, 21)), Action(ActionType.DM_USER))
    )  # a message without anything to send goes as well

    with caplog.at_level(logging.INFO, logger="discord"):
        await drop_impossible_actions(_guild(roles={20: _role()}), 5, None)  # type: ignore[arg-type]

    assert "Interactive item 5: 1 actions that could not be carried out any more were sorted out" in caplog.text
    assert "1 deleted roles were taken out of actions" in caplog.text

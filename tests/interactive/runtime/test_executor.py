from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, Member, NotFound, TextChannel

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.messages import t
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload
from features.misc.builder.interactive.outgoing.payload import OutgoingMessage
from features.misc.builder.interactive.runtime import executor
from features.misc.builder.interactive.runtime.executor import ClickContext, execute_actions, execute_role_menu
from tests.interactive.fakes import FakeMember, FakeRole

BOT_TOP = 10
LOW, HIGH = FakeRole(1, position=5), FakeRole(2, position=BOT_TOP + 5)
OTHER, WANTED = FakeRole(3, position=3), FakeRole(6, position=4)
EVERYONE, INTEGRATION = FakeRole(4, position=0, default=True), FakeRole(5, position=2, managed=True)


class _Click(ClickContext):
    """A click whose fakes can be looked at: what was sent to the person, what answered the click, what was deleted."""

    sent_channel: MagicMock
    dm: AsyncMock
    followed: AsyncMock
    deleted: AsyncMock


def _click(*held: FakeRole, language: SupportedLanguage = SupportedLanguage.ENGLISH) -> _Click:
    bot = FakeMember(id=99, roles=[FakeRole(60, position=BOT_TOP)], permissions=("manage_roles",))
    roles = {role.id: role for role in (LOW, HIGH, OTHER, WANTED, EVERYONE, INTEGRATION)}
    channel = MagicMock(spec=TextChannel)
    channel.mention = "<#7>"
    channel.send = AsyncMock()
    permissions = SimpleNamespace(view_channel=True, send_messages=True, send_messages_in_threads=True)
    channel.permissions_for.return_value = permissions
    guild: Any = SimpleNamespace(
        me=bot,
        get_role=roles.get,
        name="Clank HQ",
        get_channel_or_thread=lambda channel_id: channel if channel_id == 7 else None,
        fetch_channel=AsyncMock(side_effect=NotFound(MagicMock(status=404, reason="Not Found"), "Unknown Channel")),
    )
    member = MagicMock(spec=Member)
    member.id = 5
    member.mention = "<@5>"
    member.display_name = "Yannic"
    member.roles = list(held)
    member.guild = guild
    member.send = AsyncMock()

    interaction = MagicMock()
    interaction.guild = guild
    interaction.channel = SimpleNamespace(mention="<#1>")
    interaction.followup.send = AsyncMock()
    interaction.message.delete = AsyncMock()
    click = _Click(interaction, member, language)
    click.sent_channel = channel
    click.dm, click.followed, click.deleted = member.send, interaction.followup.send, interaction.message.delete
    return click


@pytest.fixture
def apply(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(executor, "apply_role_plan", mock)
    return mock


async def _run(click: ClickContext, actions: list[Action], *, restricted: bool = False):  # type: ignore[no-untyped-def]
    return await execute_actions(click, actions, reason="test", restricted=restricted)


async def test_roles_are_added_and_reported(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1,))])

    plan = apply.await_args_list[-1].args[1]
    assert plan.add == (1,)
    assert "<@&1>" in result.text and "Added" in result.text


async def test_a_role_above_the_bot_is_skipped_and_reported(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1, 2))])

    plan = apply.await_args_list[-1].args[1]
    assert plan.add == (1,) and plan.skipped == (2,)
    assert "Skipped" in result.text and "<@&2>" in result.text


async def test_an_item_without_actions_does_nothing(apply: AsyncMock) -> None:
    result = await _run(_click(language=SupportedLanguage.GERMAN), [])

    apply.assert_not_awaited()
    assert "Nichts zu tun" in result.text


async def test_a_reply_goes_to_the_user_alone_and_fills_the_placeholders(apply: AsyncMock) -> None:
    click = _click()
    reply = Action(ActionType.REPLY, payload=MessagePayload("Hi {user.name}, welcome to {server}! {user}"))

    result = await _run(click, [reply])

    kwargs = click.followed.await_args_list[-1].kwargs
    assert kwargs["ephemeral"] is True
    assert kwargs["content"] == "Hi Yannic, welcome to Clank HQ! <@5>"
    assert result.replied and result.text == ""  # the reply says it all


async def test_a_reply_replaces_the_automatic_role_summary(apply: AsyncMock) -> None:
    actions = [Action(ActionType.ROLE_ADD, roles=(1,)), Action(ActionType.REPLY, payload=MessagePayload("Done!"))]

    result = await _run(_click(), actions)

    apply.assert_awaited_once()
    assert result.replied and result.text == ""


async def test_a_direct_message_that_cannot_be_delivered_is_reported(apply: AsyncMock) -> None:
    click = _click()
    click.dm.side_effect = Forbidden(MagicMock(status=403, reason=""), "closed")
    action = Action(ActionType.DM_USER, payload=MessagePayload("psst"))

    result = await _run(click, [action])

    assert "couldn't message you" in result.text
    assert not result.replied


async def test_a_direct_message_is_sent(apply: AsyncMock) -> None:
    click = _click()

    result = await _run(click, [Action(ActionType.DM_USER, payload=MessagePayload("psst {user.name}"))])

    assert click.dm.await_args_list[-1].kwargs["content"] == "psst Yannic"
    assert "Private message sent" in result.text and "Done" not in result.text


async def test_a_channel_message_says_where_it_went(apply: AsyncMock) -> None:
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)

    result = await _run(_click(), [action])

    assert "Message sent" in result.text and "<#7>" in result.text
    assert result.lines == [] and not result.replied


async def test_a_deleted_message_is_confirmed(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.DELETE_MESSAGE)], restricted=True)

    assert "Message deleted" in result.text


async def test_nothing_is_confirmed_for_what_failed(apply: AsyncMock) -> None:
    click = _click()
    click.dm.side_effect = Forbidden(MagicMock(status=403, reason=""), "closed")
    click.deleted.side_effect = NotFound(MagicMock(status=404, reason=""), "gone")
    actions = [Action(ActionType.DM_USER, payload=MessagePayload("psst")), Action(ActionType.DELETE_MESSAGE)]

    result = await _run(click, actions, restricted=True)

    assert result.confirmations == []
    assert "couldn't message you" in result.text and "couldn't delete" in result.text
    assert "Private message sent" not in result.text and "Message deleted" not in result.text


async def test_every_action_of_a_combination_says_what_it_did(apply: AsyncMock) -> None:
    actions = [
        Action(ActionType.ROLE_ADD, roles=(1,)),
        Action(ActionType.DM_USER, payload=MessagePayload("psst")),
        Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7),
        Action(ActionType.DELETE_MESSAGE),
    ]

    result = await _run(_click(), actions, restricted=True)

    assert [line.split("**")[1] for line in result.text.splitlines()] == [
        "Added role:",
        "Private message sent:",
        "Message sent:",
        "Message deleted:",
    ]


async def test_a_reply_takes_over_from_the_confirmations_but_not_from_the_problems(apply: AsyncMock) -> None:
    click = _click()
    click.dm.side_effect = Forbidden(MagicMock(status=403, reason=""), "closed")
    actions = [
        Action(ActionType.REPLY, payload=MessagePayload("Welcome!")),
        Action(ActionType.DM_USER, payload=MessagePayload("psst")),
        Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7),
    ]

    result = await _run(click, actions)

    assert result.replied and len(result.confirmations) == 1
    assert result.text == result.lines[0] and "couldn't message you" in result.text  # no "message sent" next to the reply


async def test_a_german_user_gets_german_confirmations(apply: AsyncMock) -> None:
    click = _click(language=SupportedLanguage.GERMAN)

    result = await _run(click, [Action(ActionType.DM_USER, payload=MessagePayload("psst"))])

    assert "Privatnachricht gesendet" in result.text


async def test_a_channel_message_pings_nobody_but_the_user(apply: AsyncMock) -> None:
    click = _click()
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("{user} joined @everyone"), channel_id=7)

    await _run(click, [action])

    channel = click.sent_channel
    kwargs = channel.send.await_args_list[-1].kwargs
    assert kwargs["content"] == "<@5> joined @everyone"
    mentions = kwargs["allowed_mentions"]
    assert not mentions.everyone and not mentions.roles and mentions.users == [click.member]


@pytest.mark.parametrize("action_type", [ActionType.REPLY, ActionType.DM_USER, ActionType.SEND_CHANNEL])
async def test_a_stored_message_action_without_its_message_is_reported_not_raised(
    apply: AsyncMock, action_type: ActionType
) -> None:
    # a damaged or hand-edited row: the action is there, the message is not
    click = _click()

    result = await _run(click, [Action(action_type, payload=None, channel_id=7)])

    assert "could not be built" in result.text and not result.replied


async def test_a_stored_channel_message_without_its_channel_is_reported_not_raised(apply: AsyncMock) -> None:
    click = _click()

    result = await _run(click, [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=None)])

    assert "no longer exists" in result.text
    click.sent_channel.send.assert_not_awaited()


async def test_a_channel_that_is_gone_is_reported(apply: AsyncMock) -> None:
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=404)

    result = await _run(_click(), [action])

    assert "no longer exists" in result.text


async def test_the_message_is_only_deleted_for_restricted_items(apply: AsyncMock) -> None:
    click = _click()
    await _run(click, [Action(ActionType.DELETE_MESSAGE)], restricted=True)
    click.deleted.assert_awaited_once()

    other = _click()
    result = await _run(other, [Action(ActionType.DELETE_MESSAGE)], restricted=False)
    other.deleted.assert_not_awaited()
    assert "Not allowed" in result.text


async def test_deleting_the_message_comes_last(apply: AsyncMock) -> None:
    click = _click()
    order: list[str] = []
    click.deleted.side_effect = lambda: order.append("delete")
    click.dm.side_effect = lambda **_: order.append("dm")
    actions = [Action(ActionType.DELETE_MESSAGE), Action(ActionType.DM_USER, payload=MessagePayload("bye"))]

    await _run(click, actions, restricted=True)

    assert order == ["dm", "delete"]


async def test_a_role_dropdown_swaps_the_roles_of_the_menu(apply: AsyncMock) -> None:
    click = _click(LOW)

    result = await execute_role_menu(click, menu=[1, 2], selected=[2], reason="test")

    plan = apply.await_args_list[-1].args[1]
    assert plan.add == () and plan.skipped == (2,)  # 2 sits above the bot
    assert plan.remove == (1,)
    assert "Removed" in result.text


async def test_set_gives_the_chosen_roles_and_takes_the_other_ones_the_bot_can_manage_away(apply: AsyncMock) -> None:
    click = _click(EVERYONE, LOW, OTHER, INTEGRATION, HIGH)

    result = await _run(click, [Action(ActionType.ROLE_SET, roles=(WANTED.id,))])

    plan = apply.await_args_list[-1].args[1]
    assert plan.add == (WANTED.id,)
    # @everyone, the integration role and the role above the bot cannot be taken away, so they stay without a word.
    assert set(plan.remove) == {LOW.id, OTHER.id} and plan.skipped == ()
    assert "<@&6>" in result.text and "Removed" in result.text


async def test_set_to_what_the_member_has_changes_nothing(apply: AsyncMock) -> None:
    result = await _run(_click(EVERYONE, WANTED), [Action(ActionType.ROLE_SET, roles=(WANTED.id,))])

    plan = apply.await_args_list[-1].args[1]
    assert not plan.changes_anything and "Nothing changed" in result.text


# ------------------------------------------------------------------ an action that is at fault, not just this once


async def test_a_role_the_bot_cannot_hand_out_marks_the_run_as_broken(apply: AsyncMock) -> None:
    broken = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1, 2))])  # 2 is above the bot
    fine = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1,))])

    assert broken.broken and not fine.broken


async def test_a_role_that_does_not_exist_marks_the_run_as_broken(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.ROLE_REMOVE, roles=(404,))])

    assert result.broken


async def test_a_message_without_anything_to_send_marks_the_run_as_broken(apply: AsyncMock) -> None:
    for action_type in (ActionType.REPLY, ActionType.DM_USER, ActionType.SEND_CHANNEL):
        result = await _run(_click(), [Action(action_type, channel_id=7)])  # no payload: a damaged row

        assert result.broken, action_type


async def test_a_channel_that_is_gone_or_closed_to_the_bot_marks_the_run_as_broken(apply: AsyncMock) -> None:
    gone = await _run(_click(), [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=8)])
    without_channel = await _run(_click(), [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"))])
    closed_click = _click()
    closed_click.sent_channel.permissions_for.return_value = SimpleNamespace(
        view_channel=True, send_messages=False, send_messages_in_threads=False
    )
    closed = await _run(closed_click, [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)])

    assert gone.broken and without_channel.broken and closed.broken


async def test_what_may_only_have_failed_this_once_does_not_mark_the_run_as_broken(apply: AsyncMock) -> None:
    dm_click = _click()
    dm_click.dm.side_effect = Forbidden(MagicMock(status=403, reason=""), "closed")
    dm = await _run(dm_click, [Action(ActionType.DM_USER, payload=MessagePayload("psst"))])
    send_click = _click()
    send_click.sent_channel.send.side_effect = Forbidden(MagicMock(status=403, reason=""), "no")
    send = await _run(send_click, [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)])

    assert dm.lines and send.lines  # both told the user
    assert not dm.broken and not send.broken


async def test_a_message_the_bot_may_not_delete_marks_the_run_as_broken(apply: AsyncMock) -> None:
    forbidden = _click()
    forbidden.deleted.side_effect = Forbidden(MagicMock(status=403, reason=""), "no")
    gone = _click()
    gone.deleted.side_effect = NotFound(MagicMock(status=404, reason=""), "gone")

    refused = await _run(forbidden, [Action(ActionType.DELETE_MESSAGE)], restricted=True)
    already_gone = await _run(gone, [Action(ActionType.DELETE_MESSAGE)], restricted=True)

    assert refused.broken and not already_gone.broken
    assert refused.lines and already_gone.lines


async def test_deleting_without_a_restriction_is_no_fault_of_the_action(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.DELETE_MESSAGE)], restricted=False)

    assert result.lines and not result.broken


async def test_a_run_without_problems_is_not_broken(apply: AsyncMock) -> None:
    actions = [
        Action(ActionType.ROLE_ADD, roles=(1,)),
        Action(ActionType.DM_USER, payload=MessagePayload("psst")),
        Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7),
        Action(ActionType.REPLY, payload=MessagePayload("done")),
    ]

    result = await _run(_click(), actions)

    assert not result.broken and result.lines == []


async def test_a_role_dropdown_has_no_actions_that_could_be_sorted_out(apply: AsyncMock) -> None:
    result = await execute_role_menu(_click(), menu=[1, 2], selected=[2], reason="test")  # 2 is above the bot

    assert not result.broken


# ------------------------------------------------------------------ messages that are no plain texts, lost messages


@pytest.fixture
def container_message(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """What a message action makes of its payload when it is a container: a view, without text or embeds."""
    view = SimpleNamespace(name="a container message")
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(executor, "build_outgoing", lambda *args, **kwargs: OutgoingMessage(view=view))  # type: ignore[arg-type]
    return view


async def test_a_container_message_is_sent_to_the_user_as_it_is(
    apply: AsyncMock, container_message: SimpleNamespace
) -> None:
    click = _click()

    await _run(click, [Action(ActionType.DM_USER, payload=MessagePayload("x"))])

    assert click.dm.await_args_list[-1].kwargs["view"] is container_message


async def test_a_container_message_answers_the_click_as_it_is(apply: AsyncMock, container_message: SimpleNamespace) -> None:
    click = _click()

    result = await _run(click, [Action(ActionType.REPLY, payload=MessagePayload("x"))])

    kwargs = click.followed.await_args_list[-1].kwargs
    assert kwargs["view"] is container_message and kwargs["ephemeral"] is True and result.replied


@pytest.mark.parametrize("action_type", [ActionType.REPLY, ActionType.DM_USER, ActionType.SEND_CHANNEL])
async def test_a_message_action_whose_message_is_gone_is_reported_and_has_the_item_looked_at(
    apply: AsyncMock, action_type: ActionType
) -> None:
    click = _click()

    result = await _run(click, [Action(action_type, payload=None, channel_id=7)])

    assert result.text == t(SupportedLanguage.ENGLISH, "result.message_unavailable")
    assert result.broken is True and not result.replied


async def test_a_channel_message_without_a_channel_is_reported(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=None)])

    assert result.text == t(SupportedLanguage.ENGLISH, "result.channel_gone") and result.broken is True


async def test_deleting_a_message_that_is_not_known_is_taken_for_done(apply: AsyncMock) -> None:
    click = _click()
    click.interaction.message = None

    result = await _run(click, [Action(ActionType.DELETE_MESSAGE)], restricted=True)

    assert result.broken is False and result.text == t(SupportedLanguage.ENGLISH, "result.deleted")


async def test_an_action_that_runs_elsewhere_has_nothing_to_report_itself(apply: AsyncMock) -> None:
    result = await _run(_click(), [Action(ActionType.OPEN_FORM, form_id=3)])

    apply.assert_not_awaited()
    assert result.text == t(SupportedLanguage.ENGLISH, "result.no_actions")


@pytest.mark.parametrize("action_type", [ActionType.REPLY, ActionType.DM_USER, ActionType.SEND_CHANNEL])
async def test_a_message_that_turns_out_empty_is_reported_and_has_the_item_looked_at(
    apply: AsyncMock, action_type: ActionType
) -> None:
    result = await _run(_click(), [Action(action_type, payload=MessagePayload("   "), channel_id=7)])

    assert result.text == t(SupportedLanguage.ENGLISH, "result.message_unavailable")
    assert result.broken is True and not result.replied


# ------------------------------------------------------------------ did anything take effect?


async def test_a_run_where_nothing_took_effect_is_marked_so(apply: AsyncMock) -> None:
    nothing_to_do = await _run(_click(), [])
    out_of_reach = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(2,))])  # 2 is above the bot
    channel_gone = await _run(_click(), [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=404)])
    no_message = await _run(_click(), [Action(ActionType.REPLY)])  # no payload: a damaged row
    closed = _click()
    closed.dm.side_effect = Forbidden(MagicMock(status=403, reason=""), "closed")
    unreachable = await _run(closed, [Action(ActionType.DM_USER, payload=MessagePayload("psst"))])
    not_allowed = await _run(_click(), [Action(ActionType.DELETE_MESSAGE)], restricted=False)
    forbidden = _click()
    forbidden.deleted.side_effect = Forbidden(MagicMock(status=403, reason=""), "no")
    not_deleted = await _run(forbidden, [Action(ActionType.DELETE_MESSAGE)], restricted=True)

    runs = (nothing_to_do, out_of_reach, channel_gone, no_message, unreachable, not_allowed, not_deleted)
    assert [result.acted for result in runs] == [False] * len(runs)


async def test_a_run_where_something_took_effect_is_marked_so(apply: AsyncMock) -> None:
    role = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1,))])
    partly = await _run(_click(), [Action(ActionType.ROLE_ADD, roles=(1, 2))])  # 2 is skipped, 1 is handed out
    nothing_to_change = await _run(_click(LOW), [Action(ActionType.ROLE_ADD, roles=(1,))])
    reply = await _run(_click(), [Action(ActionType.REPLY, payload=MessagePayload("hi"))])
    dm = await _run(_click(), [Action(ActionType.DM_USER, payload=MessagePayload("psst"))])
    channel = await _run(_click(), [Action(ActionType.SEND_CHANNEL, payload=MessagePayload("hi"), channel_id=7)])
    deleted = await _run(_click(), [Action(ActionType.DELETE_MESSAGE)], restricted=True)

    runs = (role, partly, nothing_to_change, reply, dm, channel, deleted)
    assert [result.acted for result in runs] == [True] * len(runs)


async def test_a_message_that_went_out_counts_even_if_the_roles_were_out_of_reach(apply: AsyncMock) -> None:
    actions = [Action(ActionType.ROLE_ADD, roles=(2,)), Action(ActionType.REPLY, payload=MessagePayload("hi"))]

    result = await _run(_click(), actions)

    assert result.acted and result.broken


async def test_a_role_dropdown_where_no_role_was_in_reach_took_no_effect(apply: AsyncMock) -> None:
    out_of_reach = await execute_role_menu(_click(), menu=[2], selected=[2], reason="test")
    swapped = await execute_role_menu(_click(LOW), menu=[1, 6], selected=[6], reason="test")
    unchanged = await execute_role_menu(_click(LOW), menu=[1], selected=[1], reason="test")

    assert not out_of_reach.acted and swapped.acted and unchanged.acted

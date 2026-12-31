from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql.dml import Update

from core.db.models.global_chat.delivery import GlobalChatDelivery
from core.db.models.global_chat.departure import GlobalChatDeparture
from core.db.models.global_chat.guild import GlobalChatGuild
from core.db.models.global_chat.message import GlobalChatMessage
from core.db.models.global_chat.user import GlobalChatUser
from core.db.repositories.global_chat import (
    departure_repository,
    experience_repository,
    guild_repository,
    message_repository,
    user_repository,
)
from core.db.repositories.global_chat.departure_repository import Departure
from core.db.repositories.global_chat.experience_repository import (
    GuildDayDelta,
    UserDayDelta,
    UserDelta,
    UserStatsRecord,
)
from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.db.repositories.global_chat.message_repository import DeliveryRecord, MessageRecord
from core.enums.global_chat import DeliveryStatus, GuildStatus, MessageDesign, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from tests.db_support import FakeSession, compiled, sql, use_session

NOW = datetime(2026, 12, 7, 12, 0, 0)


def _guild_row(**fields: object) -> GlobalChatGuild:
    values: dict[str, object] = {
        "guild_id": 1,
        "channel_id": 2,
        "webhook_id": 3,
        "webhook_token": "secret-token",
        "invite_code": "abc",
        "status": GuildStatus.ACTIVE,
        "broken_reason": None,
        "joined_at": NOW,
        "design": MessageDesign.CONTAINER,  # (the database fills it in; a row made in a test has to say it itself)
    }
    values.update(fields)
    return GlobalChatGuild(**values)


def _message_fields(**fields: object) -> dict[str, object]:
    """What a stored message and its record have in common (a message that is not passed on yet)."""
    values: dict[str, object] = {
        "id": 10,
        "type": MessageType.USER,
        "author_id": 5,
        "origin_guild_id": 1,
        "origin_channel_id": 2,
        "origin_message_id": 3,
        "content": "hello",
        "attachments": None,
        "reply_to_id": None,
        "status": MessageStatus.PENDING,
        "created_at": NOW,
    }
    values.update(fields)
    return values


def _message_row(**fields: object) -> GlobalChatMessage:
    values = _message_fields(
        status=MessageStatus.DISTRIBUTED, edited_at=None, deleted_at=None, deleted_by=None, delete_reason=None, xp=0
    )
    values.update(fields)
    return GlobalChatMessage(**values)


def _message_record(**fields: object) -> MessageRecord:
    return MessageRecord(**_message_fields(**fields))  # type: ignore[arg-type]


def _delivery_row(**fields: object) -> GlobalChatDelivery:
    values: dict[str, object] = {
        "message_id": 10,
        "guild_id": 1,
        "channel_id": 2,
        "webhook_message_id": 99,
        "status": DeliveryStatus.SENT,
        "sent_at": NOW,
        "design": MessageDesign.CLASSIC,
        "status_avatar": False,
    }
    values.update(fields)
    return GlobalChatDelivery(**values)


#
#                                       SERVERS
#


def test_the_token_of_a_webhook_never_shows_up_in_a_repr() -> None:
    record = GuildRecord(1, 2, 3, "secret-token", None, GuildStatus.ACTIVE, None, NOW)

    assert "secret-token" not in repr(record)


async def test_all_connected_servers_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(scalars_result=[_guild_row(), _guild_row(guild_id=9)]))

    records = await guild_repository.list_guilds()

    assert [record.guild_id for record in records] == [1, 9]
    assert records[0] == GuildRecord(1, 2, 3, "secret-token", "abc", GuildStatus.ACTIVE, None, NOW)
    assert "ORDER BY global_chat_guild.guild_id" in sql(session.statements[0])


async def test_a_server_is_found_by_its_id_or_not(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(get_result=_guild_row()))

    found = await guild_repository.get_guild(1)

    assert found is not None
    assert found.channel_id == 2
    assert session.got == [(GlobalChatGuild, 1)]

    use_session(monkeypatch, guild_repository, FakeSession(get_result=None))
    assert await guild_repository.get_guild(1) is None


async def test_connecting_a_server_stores_it_active_and_keeps_the_time_it_joined_at(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await guild_repository.save_guild(1, 2, 3, "token", "abc")

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_guild")
    assert "ON DUPLICATE KEY UPDATE" in statement
    assert "joined_at=" not in statement.replace(" ", "")
    assert "closed_until=%s,closed_reason=%s,closed_message_id=%s" in statement.replace(
        " ", ""
    )  # (setting the chat up again opens it ...
    assert compiled(session.statements[0]).params["param_2"] is None  # ... so no time and no reason are kept)
    assert compiled(session.statements[0]).params["param_3"] is None
    assert compiled(session.statements[0]).params["param_4"] is None
    assert compiled(session.statements[0]).params["status"] == GuildStatus.ACTIVE.value
    assert session.commits == 1


@pytest.mark.parametrize(
    ("status", "stored_until", "stored_why"),
    [
        (GuildStatus.CLOSED, NOW, "Maintenance"),
        (GuildStatus.ACTIVE, None, None),
        (GuildStatus.BROKEN, None, None),
    ],
)
async def test_when_a_closed_chat_opens_again_and_why_it_was_closed_is_only_kept_for_a_closed_server(
    monkeypatch: pytest.MonkeyPatch, status: GuildStatus, stored_until: datetime | None, stored_why: str | None
) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(rowcount=1))

    await guild_repository.set_guild_status(1, status, None, NOW, "Maintenance")

    params = compiled(session.statements[0]).params
    assert params["closed_until"] == stored_until
    assert params["closed_reason"] == stored_why
    # the message that says the chat is closed stays while it stays closed, and is forgotten when it is not
    assert ("closed_message_id" in params) is (status is not GuildStatus.CLOSED)


async def test_the_pinned_message_of_a_closed_chat_is_stored_and_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await guild_repository.set_guild_closed_message(1, 555)
    await guild_repository.set_guild_closed_message(1, None)

    assert [compiled(statement).params["closed_message_id"] for statement in session.statements] == [555, None]
    assert session.commits == 2


@pytest.mark.parametrize(
    ("status", "reason", "stored_reason"),
    [
        (GuildStatus.BROKEN, "webhook_deleted", "webhook_deleted"),
        (GuildStatus.CLOSED, "ignored", None),
        (GuildStatus.ACTIVE, "ignored", None),
    ],
)
async def test_the_reason_is_only_kept_for_a_broken_server(
    monkeypatch: pytest.MonkeyPatch, status: GuildStatus, reason: str, stored_reason: str | None
) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(rowcount=1))

    assert await guild_repository.set_guild_status(1, status, reason) is True

    params = compiled(session.statements[0]).params
    assert params["status"] == status.value
    assert params["broken_reason"] == stored_reason
    assert session.commits == 1


async def test_the_state_of_a_server_that_is_not_connected_is_not_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, guild_repository, FakeSession(rowcount=0))

    assert await guild_repository.set_guild_status(1, GuildStatus.CLOSED) is False


async def test_the_invite_of_a_server_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await guild_repository.set_guild_invite(1, "xyz")

    assert compiled(session.statements[0]).params["invite_code"] == "xyz"
    assert session.commits == 1


@pytest.mark.parametrize("template", ["Hello {user}", None])
async def test_the_description_of_a_server_is_stored_or_given_back_to_the_bot(
    monkeypatch: pytest.MonkeyPatch, template: str | None
) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await guild_repository.set_guild_topic_template(1, template)

    assert sql(session.statements[0]).startswith("UPDATE global_chat_guild SET topic_template=")
    assert compiled(session.statements[0]).params["topic_template"] == template
    assert session.commits == 1


@pytest.mark.parametrize("rowcount", [0, 1])
async def test_disconnecting_says_whether_the_server_was_connected(monkeypatch: pytest.MonkeyPatch, rowcount: int) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(rowcount=rowcount))

    assert await guild_repository.delete_guild(1) is bool(rowcount)

    assert sql(session.statements[0]).startswith("DELETE FROM global_chat_guild")
    assert session.commits == 1


#
#                                       USERS
#


async def test_the_verified_users_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(
        monkeypatch,
        user_repository,
        FakeSession(
            scalars_result=[
                GlobalChatUser(user_id=1, verified_at=NOW, rules_version=2),
                GlobalChatUser(user_id=2, verified_at=None, rules_version=0),
            ]
        ),
    )

    records = await user_repository.list_verified_users()

    assert records == [user_repository.UserRecord(1, NOW, 2)]
    assert "verified_at IS NOT NULL" in sql(session.statements[0])


async def test_a_user_who_accepted_the_rules_is_stored_again_with_the_new_version(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    await user_repository.verify_user(7, 3, NOW)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_user")
    assert "ON DUPLICATE KEY UPDATE" in statement
    assert compiled(session.statements[0]).params["rules_version"] == 3
    assert session.commits == 1


#
#                                       MESSAGES
#


async def test_nothing_is_stored_for_no_messages_and_no_deliveries(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.store_messages([])
    await message_repository.store_deliveries([])
    await message_repository.set_messages_status([], MessageStatus.DISTRIBUTED)

    assert session.statements == []
    assert session.commits == 0


async def test_messages_are_stored_in_one_statement_and_never_overwritten(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.store_messages([_message_record(id=1), _message_record(id=2, content="again")])

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_message")
    assert "ON DUPLICATE KEY UPDATE id = VALUES(id)" in statement
    params = compiled(session.statements[0]).params
    assert (params["id_m0"], params["id_m1"], params["content_m1"]) == (1, 2, "again")
    assert session.commits == 1


async def test_deliveries_are_stored_and_a_stored_copy_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.store_deliveries(
        [DeliveryRecord(10, 1, 2, 99, DeliveryStatus.SENT, NOW), DeliveryRecord(10, 3, 4, None, DeliveryStatus.FAILED)]
    )

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_delivery")
    assert "ON DUPLICATE KEY UPDATE" in statement
    assert "webhook_message_id=VALUES(webhook_message_id)" in statement.replace(" ", "")
    assert "design=VALUES(design)" in statement.replace(" ", "")  # an edit needs to know how the copy looks
    assert "status_avatar=VALUES(status_avatar)" in statement.replace(" ", "")
    assert session.commits == 1


async def test_messages_change_state_but_a_deleted_one_stays_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.set_messages_status([1, 2], MessageStatus.DISTRIBUTED)

    statement = sql(session.statements[0])
    assert statement.startswith("UPDATE global_chat_message SET status=")
    assert "global_chat_message.status != " in statement
    assert session.commits == 1


async def test_an_edit_stores_the_new_text_and_the_time(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.record_edit(10, "new text", NOW)

    params = compiled(session.statements[0]).params
    assert (params["content"], params["edited_at"]) == ("new text", NOW)
    assert session.commits == 1


async def test_a_deletion_stores_who_and_why(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    await message_repository.record_deletion(10, 77, "spam", NOW)

    params = compiled(session.statements[0]).params
    assert params["status"] == MessageStatus.DELETED.value
    assert (params["deleted_by"], params["delete_reason"], params["deleted_at"]) == (77, "spam", NOW)
    assert session.commits == 1


async def test_a_message_is_found_by_its_id_or_not(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(get_result=_message_row()))

    found = await message_repository.get_message(10)

    assert found == _message_record(status=MessageStatus.DISTRIBUTED)
    assert session.got == [(GlobalChatMessage, 10)]

    use_session(monkeypatch, message_repository, FakeSession(get_result=None))
    assert await message_repository.get_message(10) is None


async def test_a_message_is_found_by_any_of_its_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(scalar_result=_message_row()))

    found = await message_repository.get_message_by_copy(1, 99)

    assert found is not None
    assert found.id == 10
    statement = sql(session.statements[0])
    assert "JOIN global_chat_delivery" in statement
    assert compiled(session.statements[0]).params["guild_id_1"] == 1

    use_session(monkeypatch, message_repository, FakeSession(scalar_result=None))
    assert await message_repository.get_message_by_copy(1, 99) is None


async def test_the_copies_of_a_message_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, message_repository, FakeSession(scalars_result=[_delivery_row(), _delivery_row(guild_id=2)]))

    deliveries = await message_repository.get_deliveries(10)

    assert deliveries == [
        DeliveryRecord(10, 1, 2, 99, DeliveryStatus.SENT, NOW),
        DeliveryRecord(10, 2, 2, 99, DeliveryStatus.SENT, NOW),
    ]


async def test_the_copies_of_several_messages_on_one_server_are_found_with_one_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(rows=[(10, 900), (11, 901), (12, None)]))

    assert await message_repository.get_copy_ids(5, [10, 11, 12]) == {10: 900, 11: 901}

    (statement,) = session.statements
    text = sql(statement)
    assert "global_chat_delivery.guild_id = " in text and "global_chat_delivery.message_id IN " in text
    assert "webhook_message_id IS NOT NULL" in text
    assert compiled(statement).params["guild_id_1"] == 5


async def test_no_messages_need_no_query_for_their_copies(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession())

    assert await message_repository.get_copy_ids(5, []) == {}
    assert session.statements == []


async def test_the_last_message_of_a_user_ignores_what_is_still_in_the_queue(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(scalar_result=_message_row()))

    found = await message_repository.last_message_of_user(5)

    assert found is not None
    assert found.author_id == 5
    statement = sql(session.statements[0])
    assert "global_chat_message.status = " in statement
    assert compiled(session.statements[0]).params["status_1"] == MessageStatus.DISTRIBUTED.value
    assert "LIMIT" in statement

    use_session(monkeypatch, message_repository, FakeSession(scalar_result=None))
    assert await message_repository.last_message_of_user(5) is None


async def test_the_message_before_one_is_the_newest_older_one_that_is_not_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(scalar_result=_message_row(id=4)))

    found = await message_repository.previous_message(5)

    assert found is not None and found.id == 4
    statement = sql(session.statements[0])
    assert "global_chat_message.id < " in statement and "global_chat_message.status != " in statement
    assert "ORDER BY global_chat_message.id DESC" in statement and "LIMIT" in statement
    assert compiled(session.statements[0]).params["id_1"] == 5

    use_session(monkeypatch, message_repository, FakeSession(scalar_result=None))
    assert await message_repository.previous_message(5) is None


async def test_the_messages_of_a_user_and_of_the_chat_come_newest_first_without_the_deleted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [_message_row(id=2), _message_row(id=1)]
    session = use_session(monkeypatch, message_repository, FakeSession(scalars_result=rows))

    of_user = await message_repository.messages_of_user(5, 3)
    in_chat = await message_repository.recent_messages(4)

    assert [message.id for message in of_user] == [2, 1]
    assert [message.id for message in in_chat] == [2, 1]
    for statement in session.statements:
        text = sql(statement)
        assert "ORDER BY global_chat_message.created_at DESC" in text
        assert "global_chat_message.status != " in text
    assert [compiled(statement).params["param_1"] for statement in session.statements] == [3, 4]


async def test_the_pending_messages_are_listed_oldest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(
        monkeypatch, message_repository, FakeSession(scalars_result=[_message_row(status=MessageStatus.PENDING)])
    )

    pending = await message_repository.pending_messages()

    assert [message.status for message in pending] == [MessageStatus.PENDING]
    assert "ORDER BY global_chat_message.id" in sql(session.statements[0])


async def test_old_messages_are_deleted_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(rowcount=42))

    assert await message_repository.delete_messages_older_than(NOW, 1000) == 42

    statement = sql(session.statements[0])
    assert statement.startswith("DELETE FROM global_chat_message")
    assert "LIMIT 1000" in statement
    assert session.commits == 1


#
#                                       DEPARTURES
#


async def test_the_time_a_server_left_is_stored_by_the_clock_of_the_database(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, departure_repository, FakeSession())

    await departure_repository.record_departure(7)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_departure")
    assert "ON DUPLICATE KEY UPDATE left_at = NOW()" in statement  # a server that left before has the time replaced
    assert compiled(session.statements[0]).params["guild_id"] == 7
    assert session.commits == 1


@pytest.mark.parametrize(("found", "long_ago"), [(7, True), (None, False)])
async def test_it_is_known_when_a_server_left_and_whether_that_was_long_ago(
    monkeypatch: pytest.MonkeyPatch, found: int | None, long_ago: bool
) -> None:
    session = use_session(
        monkeypatch,
        departure_repository,
        FakeSession(get_result=GlobalChatDeparture(guild_id=7, left_at=NOW), scalar_result=found),
    )

    assert await departure_repository.get_departure(7, 24) == Departure(NOW, long_ago)

    assert session.got == [(GlobalChatDeparture, 7)]
    assert "left_at <= NOW() - INTERVAL 24 HOUR" in sql(session.statements[0])


async def test_a_server_that_never_left_has_no_departure(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, departure_repository, FakeSession(get_result=None))

    assert await departure_repository.get_departure(7, 24) is None

    assert session.statements == []  # (nothing else is asked)


async def test_the_design_of_a_server_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await guild_repository.set_guild_design(1, MessageDesign.CLASSIC)

    statement = sql(session.statements[0])
    assert statement.startswith("UPDATE global_chat_guild SET design=")
    assert compiled(session.statements[0]).params["design"] is MessageDesign.CLASSIC
    assert session.commits == 1


@pytest.mark.parametrize(
    ("store", "values"),
    [
        (lambda: guild_repository.set_guild_description(1, "All about games"), {"description": "All about games"}),
        (lambda: guild_repository.set_guild_invite_public(1, False), {"invite_public": False}),
        (
            lambda: guild_repository.set_guild_webhook_identity(1, "Relay", b"picture"),
            {"webhook_name": "Relay", "webhook_avatar": b"picture"},
        ),
    ],
)
async def test_the_profile_of_a_server_is_stored(
    monkeypatch: pytest.MonkeyPatch, store: Callable[[], Awaitable[None]], values: dict[str, object]
) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession())

    await store()

    assert sql(session.statements[0]).startswith("UPDATE global_chat_guild SET ")
    params = compiled(session.statements[0]).params
    assert {name: params[name] for name in values} == values
    assert session.commits == 1


async def test_the_picture_of_a_webhook_is_only_loaded_when_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(scalar_result=b"picture"))

    assert await guild_repository.get_guild_webhook_avatar(1) == b"picture"
    assert sql(session.statements[0]).startswith("SELECT global_chat_guild.webhook_avatar ")

    session = use_session(monkeypatch, guild_repository, FakeSession(scalars_result=[_guild_row()]))
    await guild_repository.list_guilds()
    assert "webhook_avatar" not in sql(session.statements[0])


async def test_the_users_who_changed_a_setting_are_listed_with_their_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    row = GlobalChatUser(
        user_id=7,
        nickname="Anna",
        nickname_locked=True,
        nickname_changed_at=NOW,
        profile_link=False,
        status_avatar=False,
        mention_dm=False,
        card_colour=0x5865F2,
        message_colour=0x3498DB,
        rank_name="Kaffeekönig",
    )
    session = use_session(monkeypatch, user_repository, FakeSession(scalars_result=[row]))

    assert await user_repository.list_user_settings() == [
        user_repository.UserSettings(7, "Anna", True, NOW, False, False, False, 0x5865F2, 0x3498DB, "Kaffeekönig")
    ]
    statement = sql(session.statements[0])
    for condition in (
        "nickname IS NOT NULL",
        "nickname_locked IS true",
        "nickname_changed_at IS NOT NULL",
        "profile_link IS false",
        "status_avatar IS false",
        "mention_dm IS false",
        "card_colour IS NOT NULL",
        "message_colour IS NOT NULL",
        "rank_name IS NOT NULL",
    ):
        assert condition in statement


@pytest.mark.parametrize("column", ["card_colour", "message_colour"])
@pytest.mark.parametrize("colour", [0x5865F2, 0, None])
async def test_a_colour_is_written_without_touching_the_rest(
    monkeypatch: pytest.MonkeyPatch, column: str, colour: int | None
) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    await getattr(user_repository, f"set_user_{column}")(7, colour)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_user")
    assert statement.endswith(f"ON DUPLICATE KEY UPDATE {column} = VALUES({column})")
    assert compiled(session.statements[0]).params[column] == colour
    assert session.commits == 1


@pytest.mark.parametrize("name", ["Kaffeekönig", None])
async def test_the_name_of_a_rank_is_written_without_touching_the_rest(
    monkeypatch: pytest.MonkeyPatch, name: str | None
) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    await user_repository.set_user_rank_name(7, name)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_user")
    assert statement.endswith("ON DUPLICATE KEY UPDATE rank_name = VALUES(rank_name)")
    assert compiled(session.statements[0]).params["rank_name"] == name
    assert session.commits == 1


@pytest.mark.parametrize("toggle", list(user_repository.UserToggle))
async def test_a_setting_is_switched_without_touching_the_others(
    monkeypatch: pytest.MonkeyPatch, toggle: user_repository.UserToggle
) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    await user_repository.set_user_toggle(7, toggle, False)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_user")
    assert statement.endswith(f"ON DUPLICATE KEY UPDATE {toggle.value} = VALUES({toggle.value})")
    assert compiled(session.statements[0]).params[toggle.value] is False
    assert session.commits == 1


async def test_a_nickname_is_written_into_the_row_of_the_user_only(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    assert await user_repository.set_user_nickname(7, "Anna", "anna", NOW)

    insert, change = (sql(statement) for statement in session.statements)
    # (the row first, without the name: a duplicate name must never update the row of somebody else)
    assert insert.startswith("INSERT INTO global_chat_user") and "nickname_key" not in insert
    assert change.startswith("UPDATE global_chat_user SET nickname=") and "WHERE global_chat_user.user_id" in change
    assert compiled(session.statements[1]).params["nickname_key"] == "anna"
    assert session.commits == 1


class _TakenSession(FakeSession):
    """A database in which every nickname is somebody else's already."""

    async def execute(self, statement: object) -> Any:
        if isinstance(statement, Update):
            raise IntegrityError("UPDATE", {}, Exception("Duplicate entry"))
        return await super().execute(statement)


async def test_a_nickname_somebody_else_has_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _TakenSession()
    use_session(monkeypatch, user_repository, session)

    assert not await user_repository.set_user_nickname(7, "Anna", "anna", NOW)
    assert session.commits == 0


async def test_a_nickname_is_taken_away_and_the_wait_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, user_repository, FakeSession())

    await user_repository.reset_user_nickname(7)

    statement = sql(session.statements[0])
    assert statement.startswith("UPDATE global_chat_user SET nickname=") and "nickname_changed_at" not in statement
    assert compiled(session.statements[0]).params["nickname_key"] is None
    assert session.commits == 1


async def test_the_own_design_of_a_server_is_stored_with_its_template(monkeypatch: pytest.MonkeyPatch) -> None:
    german = {"kind": "container", "content": "", "data": []}
    english = {"kind": "embed", "content": "hi", "data": []}
    row = _guild_row(custom_template={"de": german})
    session = use_session(monkeypatch, guild_repository, FakeSession(get_result=row))

    await guild_repository.set_guild_custom_design(1, MessageDesign.CUSTOM_EMBED, SupportedLanguage.ENGLISH, english)

    assert row.custom_template == {"de": german, "en": english}  # (the other language stays)
    assert row.design is MessageDesign.CUSTOM_EMBED
    assert session.get_options == [{"with_for_update": True}] and session.commits == 1


async def test_the_own_design_of_a_server_that_is_gone_is_not_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_repository, FakeSession(get_result=None))

    await guild_repository.set_guild_custom_design(1, MessageDesign.CUSTOM_EMBED, SupportedLanguage.ENGLISH, {})

    assert session.commits == 0


#
#                                       EXPERIENCE
#


async def test_the_statistics_of_all_users_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, experience_repository, FakeSession(rows=[(5, 500, 30), (6, 0, 1)]))

    assert await experience_repository.list_user_stats() == [UserStatsRecord(5, 500, 30), UserStatsRecord(6, 0, 1)]


async def test_experience_is_added_to_the_rows_in_one_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, experience_repository, FakeSession())

    await experience_repository.add_experience(
        [UserDelta(5, 20, 1, NOW)], [UserDayDelta(5, NOW.date(), 20, 1)], [GuildDayDelta(1, NOW.date(), 1)]
    )

    texts = [sql(statement) for statement in session.statements]
    assert [text.split()[2] for text in texts] == ["global_chat_user_stats", "global_chat_user_day", "global_chat_guild_day"]
    assert all("ON DUPLICATE KEY UPDATE" in text for text in texts)
    assert "coalesce(VALUES(last_xp_at), global_chat_user_stats.last_xp_at)" in texts[0]
    assert session.commits == 1


@pytest.mark.parametrize("kind", ["nothing", "users", "guild days"])
async def test_only_what_there_is_gets_written(monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    session = use_session(monkeypatch, experience_repository, FakeSession())

    await experience_repository.add_experience(
        [UserDelta(5, 20, 1, None)] if kind == "users" else [],
        [],
        [GuildDayDelta(1, NOW.date(), 1)] if kind == "guild days" else [],
    )

    assert (len(session.statements), session.commits) == ((0, 0) if kind == "nothing" else (1, 1))


async def test_old_days_are_deleted_from_both_tables_in_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, experience_repository, FakeSession(rowcount=7))

    assert await experience_repository.delete_days_before(NOW.date(), 100) == 7

    assert [sql(statement).split()[2] for statement in session.statements] == [
        "global_chat_user_day",
        "global_chat_guild_day",
    ]
    assert all("LIMIT 100" in sql(statement) for statement in session.statements)
    assert session.commits == 1

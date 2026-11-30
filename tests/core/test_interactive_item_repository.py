from datetime import datetime, timedelta

import pytest

from core.db.models.interactive_builder.interactive_item import InteractiveItem
from core.db.repositories.interactive_builder import interactive_item_repository as repo
from tests.db_support import FakeSession, compiled, sql, use_session


def _row(item_id: int = 5, **fields: object) -> InteractiveItem:
    values: dict[str, object] = {
        "id": item_id,
        "guild_id": 1,
        "creator_id": 2,
        "channel_id": 3,
        "message_id": 4,
        "kind": "button",
        "config": {"actions": []},
    }
    values.update(fields)
    return InteractiveItem(**values)


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    return use_session(monkeypatch, repo, FakeSession())


def _params(session: FakeSession, index: int = 0) -> dict[str, object]:
    return dict(compiled(session.statements[index]).params)


# ------------------------------------------------------------------ one item


async def test_a_new_item_is_stored_without_a_message_and_gets_its_id(session: FakeSession) -> None:
    item_id = await repo.create_item(1, 2, "button", {"actions": []})

    (row,) = session.added
    assert (row.guild_id, row.creator_id, row.kind, row.config) == (1, 2, "button", {"actions": []})
    assert row.channel_id is None and row.message_id is None
    assert item_id == row.id and session.commits == 1


async def test_an_item_can_be_created_for_a_channel_already(session: FakeSession) -> None:
    await repo.create_item(1, 2, "button", {}, channel_id=33)

    assert session.added[0].channel_id == 33


async def test_an_item_is_found_by_its_id_as_a_record(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, repo, FakeSession(get_result=_row()))

    record = await repo.get_item(5)

    assert session.got == [(InteractiveItem, 5)]
    assert record is not None
    assert (record.id, record.guild_id, record.creator_id, record.channel_id, record.message_id) == (5, 1, 2, 3, 4)
    assert record.kind == "button" and record.config_data == {"actions": []}


async def test_an_item_that_does_not_exist_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, repo, FakeSession(get_result=None))

    assert await repo.get_item(404) is None


async def test_a_config_that_is_no_object_counts_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, repo, FakeSession(get_result=_row(config=["not", "an", "object"])))

    record = await repo.get_item(5)

    assert record is not None and record.config_data == {}


async def test_the_config_of_an_item_is_replaced(session: FakeSession) -> None:
    await repo.update_item_config(5, {"actions": [{"type": "reply"}]})

    assert sql(session.statements[0]).startswith("UPDATE ")
    assert {"actions": [{"type": "reply"}]} in _params(session).values() and 5 in _params(session).values()
    assert session.commits == 1


# ------------------------------------------------------------------ several items


async def test_several_items_are_found_by_their_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, repo, FakeSession(scalars_result=[_row(5), _row(6)]))

    records = await repo.get_items({5, 6, 7})

    assert [record.id for record in records] == [5, 6]
    assert "ORDER BY" in sql(session.statements[0])


async def test_no_ids_ask_for_nothing(session: FakeSession) -> None:
    assert await repo.get_items([]) == []
    assert session.statements == []


async def test_the_items_of_a_message_are_listed_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, repo, FakeSession(scalars_result=[_row(5), _row(6)]))

    records = await repo.list_items_for_message(4)

    assert [record.id for record in records] == [5, 6]
    assert 4 in _params(session).values() and "ORDER BY" in sql(session.statements[0])


async def test_items_are_attached_to_their_message(session: FakeSession) -> None:
    await repo.attach_items_to_message([5, 6], 3, 4)

    assert sql(session.statements[0]).startswith("UPDATE ")
    values = list(_params(session).values())
    assert 3 in values and 4 in values and session.commits == 1


async def test_attaching_no_items_does_nothing(session: FakeSession) -> None:
    await repo.attach_items_to_message([], 3, 4)

    assert session.statements == [] and session.commits == 0


# ------------------------------------------------------------------ dropping items


async def test_items_are_deleted_by_id(session: FakeSession) -> None:
    await repo.delete_items([5, 6])

    assert sql(session.statements[0]).startswith("DELETE FROM ") and session.commits == 1


async def test_deleting_no_items_does_nothing(session: FakeSession) -> None:
    await repo.delete_items([])
    await repo.delete_items_for_messages([])

    assert session.statements == [] and session.commits == 0


async def test_the_items_of_messages_are_deleted(session: FakeSession) -> None:
    await repo.delete_items_for_messages([4, 5])

    assert "message_id IN" in sql(session.statements[0]) and session.commits == 1


async def test_the_items_of_a_channel_are_deleted(session: FakeSession) -> None:
    await repo.delete_items_for_channel(3)

    assert "channel_id = " in sql(session.statements[0]) and 3 in _params(session).values() and session.commits == 1


async def test_the_items_of_a_guild_are_deleted(session: FakeSession) -> None:
    await repo.delete_items_for_guild(1)

    assert "guild_id = " in sql(session.statements[0]) and 1 in _params(session).values() and session.commits == 1


# ------------------------------------------------------------------ what the cleanup asks


async def test_the_guilds_that_have_items_are_listed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, repo, FakeSession(scalars_result=[1, 2]))

    assert await repo.list_stored_guild_ids() == [1, 2]
    assert sql(session.statements[0]).startswith("SELECT DISTINCT ")


async def test_the_messages_that_have_items_are_listed_once_and_without_gaps(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(1, 3, 4), (1, 3, 5), (1, None, 6), (1, 3, None)]  # the last two are not messages the cleanup could ask for
    session = use_session(monkeypatch, repo, FakeSession(rows=rows))

    messages = await repo.list_stored_messages()

    assert [(m.guild_id, m.channel_id, m.message_id) for m in messages] == [(1, 3, 4), (1, 3, 5)]
    assert sql(session.statements[0]).startswith("SELECT DISTINCT ") and "IS NOT NULL" in sql(session.statements[0])


async def test_items_that_never_got_a_message_are_deleted_after_a_while(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2026, 11, 30, 3, 0, 0)
    session = use_session(monkeypatch, repo, FakeSession(scalar_result=now, rowcount=4))

    deleted = await repo.delete_unattached_items(timedelta(days=1))

    assert deleted == 4 and session.commits == 1
    delete_statement = session.statements[1]
    assert sql(delete_statement).startswith("DELETE FROM ") and "message_id IS NULL" in sql(delete_statement)
    assert now - timedelta(days=1) in _params(session, 1).values()  # measured by the clock of the database


# ------------------------------------------------------------------ who used what


async def test_a_first_use_is_recorded_and_a_second_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    first = use_session(monkeypatch, repo, FakeSession(rowcount=1))
    assert await repo.reserve_use(5, "", 9) is True
    assert sql(first.statements[0]).startswith("INSERT IGNORE INTO ") and first.commits == 1

    use_session(monkeypatch, repo, FakeSession(rowcount=0))
    assert await repo.reserve_use(5, "", 9) is False


@pytest.mark.parametrize(("found", "expected"), [(9, True), (None, False)])
async def test_a_use_is_looked_up_without_counting_one(
    monkeypatch: pytest.MonkeyPatch, found: object, expected: bool
) -> None:
    session = use_session(monkeypatch, repo, FakeSession(scalar_result=found))

    assert await repo.has_used(5, "", 9) is expected
    assert session.commits == 0


async def test_a_use_is_given_back(session: FakeSession) -> None:
    await repo.release_use(5, "o1", 9)

    assert sql(session.statements[0]).startswith("DELETE FROM ")
    assert {5, "o1", 9} <= set(_params(session).values()) and session.commits == 1


async def test_everybody_may_use_an_item_once_more_after_a_reset(session: FakeSession) -> None:
    await repo.reset_uses(5)

    assert sql(session.statements[0]).startswith("DELETE FROM ") and 5 in _params(session).values()
    assert session.commits == 1

from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from core.db.models.container_builder.container_template import ContainerTemplate
from core.db.models.embed_builder.embed_template import EmbedTemplate
from core.db.models.template_library.template_folder import TemplateFolder
from core.db.models.template_library.template_usage import TemplateUsage
from core.db.models.template_library.template_user_state import TemplateUserState
from core.db.repositories.container_builder import container_template_repository as containers
from core.db.repositories.embed_builder import embed_template_repository as embeds
from core.db.repositories.template_library import (
    folder_repository,
    template_repository,
    usage_repository,
    user_state_repository,
)
from tests.db_support import FakeSession, compiled, sql, use_session
from tests.shared_support import dicts


def _embed_row(**fields: object) -> EmbedTemplate:
    values: dict[str, object] = {
        "id": 1,
        "user_id": 7,
        "guild_id": 0,
        "name": "Welcome",
        "icon": "👋",
        "message_content": "Hello",
        "embeds": [{"title": "x"}],
        "components": [[{"label": "a"}], [{"label": "b"}]],
    }
    values.update(fields)
    return EmbedTemplate(**values)


def _container_row(**fields: object) -> ContainerTemplate:
    values: dict[str, object] = {
        "id": 2,
        "user_id": 7,
        "guild_id": 0,
        "name": "Rules",
        "icon": "📜",
        "components": [{"kind": "text_display"}],
    }
    values.update(fields)
    return ContainerTemplate(**values)


def _info_row(**fields: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "id": 1,
        "user_id": 7,
        "guild_id": 0,
        "name": "Welcome",
        "icon": "👋",
        "folder_id": None,
        "created_at": datetime(2025, 12, 1),
        "updated_at": datetime(2026, 1, 1),
    }
    values.update(fields)
    return SimpleNamespace(**values)


# ------------------------------------------------------------------ embed templates


async def test_an_embed_template_comes_back_with_its_payload_and_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession(get_result=_embed_row()))

    record = await embeds.get_template(1)

    assert record is not None
    assert (record.id, record.user_id, record.guild_id) == (1, 7, 0)
    assert (record.name, record.icon, record.content) == ("Welcome", "👋", "Hello")
    assert record.embeds_data == [{"title": "x"}] and record.rows_data == [[{"label": "a"}], [{"label": "b"}]]
    assert session.got == [(EmbedTemplate, 1)]


async def test_a_template_that_is_gone_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, embeds, FakeSession(get_result=None))
    use_session(monkeypatch, containers, FakeSession(get_result=None))

    assert await embeds.get_template(1) is None
    assert await containers.get_template(1) is None


async def test_what_is_stored_in_a_damaged_embed_template_counts_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    mixed = _embed_row(components=[[{"label": "a"}], "junk", {"also": "junk"}])
    use_session(monkeypatch, embeds, FakeSession(get_result=mixed))
    assert (await embeds.get_template(1)).rows_data == [[{"label": "a"}]]  # type: ignore[union-attr]

    damaged = _embed_row(embeds={"not": "a list"}, components="nothing")
    use_session(monkeypatch, embeds, FakeSession(get_result=damaged))
    record = await embeds.get_template(1)
    assert record is not None
    assert record.embeds_data == []
    assert record.rows_data == []


async def test_an_embed_template_is_created_or_replaced_by_its_owner_and_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession(scalar_result=41))

    template_id = await embeds.upsert_template(
        7, 0, "Welcome", "👋", "Hello", dicts({"title": "x"}), [dicts({"label": "a"})], 3
    )

    assert template_id == 41
    insert, lookup = session.statements
    text = sql(insert)
    assert text.startswith("INSERT INTO ") and "ON DUPLICATE KEY UPDATE" in text
    assert "created_at" not in text.split("ON DUPLICATE KEY UPDATE")[1]  # a replaced template keeps its age
    assert "updated_at = now()" in text and "folder_id = VALUES(folder_id)" in text
    assert {7, 0, "Welcome"} <= set(compiled(lookup).params.values()) and session.commits == 1


async def test_a_template_in_no_folder_stores_none(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession(scalar_result=1))

    await embeds.upsert_template(7, 0, "Welcome", "👋", "", [], [], None)

    assert None in compiled(session.statements[0]).params.values()


# ------------------------------------------------------------------ container templates


async def test_a_container_template_comes_back_with_its_payload_and_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, containers, FakeSession(get_result=_container_row(user_id=0, guild_id=9)))

    record = await containers.get_template(2)

    assert record is not None
    assert (record.id, record.user_id, record.guild_id) == (2, 0, 9)
    assert (record.name, record.icon, record.components_data) == ("Rules", "📜", [{"kind": "text_display"}])


async def test_what_is_stored_in_a_damaged_container_template_counts_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, containers, FakeSession(get_result=_container_row(components="junk")))

    record = await containers.get_template(2)

    assert record is not None
    assert record.components_data == []


async def test_a_container_template_is_created_or_replaced_by_its_owner_and_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, containers, FakeSession(scalar_result=8))

    template_id = await containers.upsert_template(0, 9, "Rules", "📜", dicts({"kind": "text_display"}), None)

    assert template_id == 8
    (insert, _lookup) = session.statements
    text = sql(insert)
    assert text.startswith("INSERT INTO ") and "ON DUPLICATE KEY UPDATE" in text
    assert "created_at" not in text.split("ON DUPLICATE KEY UPDATE")[1] and "updated_at = now()" in text
    assert session.commits == 1


# ------------------------------------------------------------------ what the library knows of a template


async def test_the_templates_of_a_user_and_of_their_server_are_listed_without_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = use_session(monkeypatch, template_repository, FakeSession(rows=[_info_row()]))

    infos = await template_repository.list_infos(7, 9)

    assert len(infos) == 2 and {info.kind for info in infos} == {"embed", "container"}  # one query per kind
    first = infos[0]
    assert (first.id, first.user_id, first.guild_id, first.name, first.folder_id) == (1, 7, 0, "Welcome", None)
    text = sql(session.statements[0])
    assert "ORDER BY" in text and "embeds" not in text.split("FROM")[0]  # the payload is not loaded
    assert 9 in compiled(session.statements[0]).params.values()


async def test_without_a_server_only_the_personal_templates_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, template_repository, FakeSession(rows=[_info_row()]))

    await template_repository.list_infos(7, 0)

    assert " OR " not in sql(session.statements[0])


async def test_the_info_of_one_template(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, template_repository, FakeSession(get_result=_embed_row(folder_id=4)))

    info = await template_repository.get_info("embed", 1)

    assert info is not None
    assert (info.kind, info.folder_id) == ("embed", 4)
    assert session.got == [(EmbedTemplate, 1)]
    assert await template_repository.get_info("nonsense", 1) is None


async def test_a_template_that_is_gone_has_no_info(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, template_repository, FakeSession(get_result=None))

    assert await template_repository.get_info("container", 1) is None


async def test_the_templates_of_an_owner_are_counted_over_both_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, template_repository, FakeSession(scalar_result=4))

    assert await template_repository.count_owned(7, 0) == 8  # four of each kind


@pytest.mark.parametrize(
    ("change", "arguments", "column"),
    [
        (template_repository.rename_template, ("New",), "name"),
        (template_repository.set_folder, (3,), "folder_id"),
    ],
)
async def test_a_template_is_changed_by_its_id(
    monkeypatch: pytest.MonkeyPatch, change: object, arguments: tuple[object, ...], column: str
) -> None:
    session = use_session(monkeypatch, template_repository, FakeSession(rowcount=1))

    assert await change("embed", 5, *arguments) is True  # type: ignore[operator]

    (statement,) = session.statements
    assert sql(statement).startswith("UPDATE ") and column in sql(statement) and session.commits == 1
    assert 5 in compiled(statement).params.values()


async def test_changing_a_template_that_is_gone_or_a_kind_that_is_none_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, template_repository, FakeSession(rowcount=0))

    assert await template_repository.rename_template("embed", 5, "New") is False
    assert await template_repository.rename_template("nonsense", 5, "New") is False
    assert await template_repository.delete_template("nonsense", 5) is False


async def test_a_name_that_is_taken_cannot_be_given(monkeypatch: pytest.MonkeyPatch) -> None:
    class Taken(FakeSession):
        async def execute(self, statement: object) -> object:
            raise IntegrityError("update", {}, Exception("duplicate"))

    use_session(monkeypatch, template_repository, Taken())

    assert await template_repository.rename_template("container", 5, "Taken") is False


async def test_a_template_is_deleted_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, template_repository, FakeSession(rowcount=1))

    assert await template_repository.delete_template("container", 5) is True

    (statement,) = session.statements
    assert sql(statement).startswith("DELETE FROM ") and 5 in compiled(statement).params.values() and session.commits == 1


# ------------------------------------------------------------------ folders


def _folder(**fields: object) -> TemplateFolder:
    values: dict[str, object] = {"id": 3, "user_id": 7, "guild_id": 0, "name": "Welcome", "emoji": "📁"}
    values.update(fields)
    return TemplateFolder(**values)


async def test_the_folders_of_an_owner_are_listed_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, folder_repository, FakeSession(scalars_result=[_folder()]))

    (record,) = await folder_repository.list_folders(7, 0)

    assert (record.id, record.user_id, record.guild_id, record.name, record.emoji) == (3, 7, 0, "Welcome", "📁")
    assert "ORDER BY" in sql(session.statements[0])


async def test_a_folder_is_found_by_its_id_or_not_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, folder_repository, FakeSession(get_result=_folder()))
    found = await folder_repository.get_folder(3)
    assert found is not None
    assert found.name == "Welcome"

    use_session(monkeypatch, folder_repository, FakeSession(get_result=None))
    assert await folder_repository.get_folder(3) is None


async def test_the_folders_of_an_owner_are_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, folder_repository, FakeSession(scalar_result=5))

    assert await folder_repository.count_folders(7, 0) == 5


async def test_a_folder_is_created_and_gets_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, folder_repository, FakeSession())

    folder_id = await folder_repository.create_folder(7, 0, "Welcome", "📁")

    assert folder_id == 1000 and session.commits == 1
    (row,) = session.added
    assert (row.user_id, row.guild_id, row.name, row.emoji) == (7, 0, "Welcome", "📁")


async def test_a_folder_name_that_is_taken_creates_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    class Taken(FakeSession):
        async def commit(self) -> None:
            raise IntegrityError("insert", {}, Exception("duplicate"))

    use_session(monkeypatch, folder_repository, Taken())

    assert await folder_repository.create_folder(7, 0, "Welcome", "📁") is None


async def test_a_folder_is_renamed_and_deleted_by_its_id(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, folder_repository, FakeSession(rowcount=1))

    assert await folder_repository.rename_folder(3, "New", "🎉") is True
    assert await folder_repository.delete_folder(3) is True

    rename, delete = session.statements
    assert sql(rename).startswith("UPDATE ") and sql(delete).startswith("DELETE FROM ") and session.commits == 2


async def test_a_folder_that_is_gone_cannot_be_renamed_or_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, folder_repository, FakeSession(rowcount=0))

    assert await folder_repository.rename_folder(3, "New", "🎉") is False
    assert await folder_repository.delete_folder(3) is False


async def test_a_folder_cannot_take_a_name_that_is_taken(monkeypatch: pytest.MonkeyPatch) -> None:
    class Taken(FakeSession):
        async def execute(self, statement: object) -> object:
            raise IntegrityError("update", {}, Exception("duplicate"))

    use_session(monkeypatch, folder_repository, Taken())

    assert await folder_repository.rename_folder(3, "Taken", "🎉") is False


# ------------------------------------------------------------------ favourites and what was used last


async def test_what_a_user_keeps_for_their_templates_is_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    row = TemplateUserState(user_id=7, kind="embed", template_id=1, favourite=True, last_used_at=datetime(2026, 1, 2))
    use_session(monkeypatch, user_state_repository, FakeSession(scalars_result=[row]))

    (state,) = await user_state_repository.list_states(7)

    assert (state.kind, state.template_id, state.favourite, state.last_used_at) == ("embed", 1, True, datetime(2026, 1, 2))


async def test_a_favourite_and_a_use_are_upserts_that_leave_the_other_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, user_state_repository, FakeSession())

    await user_state_repository.set_favourite(7, "embed", 1, True)
    await user_state_repository.touch_used(7, "embed", 1)

    favourite, used = (sql(statement) for statement in session.statements)
    assert favourite.endswith("ON DUPLICATE KEY UPDATE favourite = VALUES(favourite)")  # nothing else is touched
    assert used.endswith("ON DUPLICATE KEY UPDATE last_used_at = now()") and session.commits == 2


async def test_what_users_kept_for_a_deleted_template_is_forgotten(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, user_state_repository, FakeSession())

    await user_state_repository.delete_states_of_template("embed", 1)

    (statement,) = session.statements
    assert sql(statement).startswith("DELETE FROM ") and {"embed", 1} <= set(compiled(statement).params.values())


# ------------------------------------------------------------------ where templates are used


async def test_a_usage_is_recorded_once(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, usage_repository, FakeSession())

    await usage_repository.record_usage("embed", 1, 9, "interactive", "item:5")

    (statement,) = session.statements
    assert sql(statement).startswith("INSERT INTO ") and "ON DUPLICATE KEY UPDATE" in sql(statement) and session.commits == 1


async def test_the_usages_of_a_template_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    row = TemplateUsage(id=4, kind="embed", template_id=1, guild_id=9, module="interactive", reference="item:5")
    use_session(monkeypatch, usage_repository, FakeSession(scalars_result=[row]))

    (usage,) = await usage_repository.list_usages("embed", 1)

    assert (usage.id, usage.guild_id, usage.module, usage.reference) == (4, 9, "interactive", "item:5")


async def test_usages_are_forgotten_one_by_one_by_place_or_by_template(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, usage_repository, FakeSession(rowcount=3))

    await usage_repository.delete_usage(4)
    await usage_repository.delete_usages_of_reference("interactive", "item:5")
    forgotten = await usage_repository.delete_usages_of_template("embed", 1)

    assert forgotten == 3 and session.commits == 3
    assert all(sql(statement).startswith("DELETE FROM ") for statement in session.statements)

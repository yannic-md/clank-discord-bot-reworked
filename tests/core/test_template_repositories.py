import pytest

from core.db.models.container_builder.container_template import ContainerTemplate
from core.db.models.embed_builder.embed_template import EmbedTemplate
from core.db.repositories.container_builder import container_template_repository as containers
from core.db.repositories.embed_builder import embed_template_repository as embeds
from tests.db_support import FakeSession, compiled, sql, use_session


def _embed_row(**fields: object) -> EmbedTemplate:
    values: dict[str, object] = {
        "user_id": 7,
        "name": "Welcome",
        "icon": "👋",
        "message_content": "Hello",
        "embeds": [{"title": "x"}],
        "components": [[{"label": "a"}], [{"label": "b"}]],
    }
    values.update(fields)
    return EmbedTemplate(**values)


def _container_row(**fields: object) -> ContainerTemplate:
    values: dict[str, object] = {"user_id": 7, "name": "Rules", "icon": "📜", "components": [{"kind": "text_display"}]}
    values.update(fields)
    return ContainerTemplate(**values)


# ------------------------------------------------------------------ embed templates


async def test_the_embed_templates_of_a_user_are_listed_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession(scalars_result=[_embed_row()]))

    (record,) = await embeds.list_user_templates(7)

    assert (record.name, record.icon, record.content) == ("Welcome", "👋", "Hello")
    assert record.embeds_data == [{"title": "x"}] and record.rows_data == [[{"label": "a"}], [{"label": "b"}]]
    assert "ORDER BY" in sql(session.statements[0])
    assert 7 in compiled(session.statements[0]).params.values()


async def test_what_is_stored_in_a_damaged_embed_template_counts_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    damaged = _embed_row(embeds={"not": "a list"}, components="nothing")
    mixed = _embed_row(name="Mixed", components=[[{"label": "a"}], "junk", {"also": "junk"}])
    use_session(monkeypatch, embeds, FakeSession(scalars_result=[damaged, mixed]))

    first, second = await embeds.list_user_templates(7)

    assert first.embeds_data == [] and first.rows_data == []
    assert second.rows_data == [[{"label": "a"}]]  # only what is a row is kept


async def test_an_embed_template_is_created_or_replaced_by_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession())

    await embeds.upsert_user_template(7, "Welcome", "👋", "Hello", [{"title": "x"}], [[{"label": "a"}]])

    (statement,) = session.statements
    text = sql(statement)
    assert text.startswith("INSERT INTO ") and "ON DUPLICATE KEY UPDATE" in text
    assert "created_at" not in text.split("ON DUPLICATE KEY UPDATE")[1]  # a replaced template keeps its age
    assert "updated_at = now()" in text
    assert session.commits == 1


async def test_an_embed_template_is_deleted_by_user_and_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, embeds, FakeSession())

    await embeds.delete_user_template(7, "Welcome")

    (statement,) = session.statements
    assert sql(statement).startswith("DELETE FROM ")
    assert set(compiled(statement).params.values()) == {7, "Welcome"} and session.commits == 1


# ------------------------------------------------------------------ container templates


async def test_the_container_templates_of_a_user_are_listed_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, containers, FakeSession(scalars_result=[_container_row()]))

    (record,) = await containers.list_user_templates(7)

    assert (record.name, record.icon, record.components_data) == ("Rules", "📜", [{"kind": "text_display"}])
    assert "ORDER BY" in sql(session.statements[0]) and 7 in compiled(session.statements[0]).params.values()


async def test_what_is_stored_in_a_damaged_container_template_counts_as_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    use_session(monkeypatch, containers, FakeSession(scalars_result=[_container_row(components="junk")]))

    (record,) = await containers.list_user_templates(7)

    assert record.components_data == []


async def test_a_container_template_is_created_or_replaced_by_its_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, containers, FakeSession())

    await containers.upsert_user_template(7, "Rules", "📜", [{"kind": "text_display"}])

    (statement,) = session.statements
    text = sql(statement)
    assert text.startswith("INSERT INTO ") and "ON DUPLICATE KEY UPDATE" in text
    assert "created_at" not in text.split("ON DUPLICATE KEY UPDATE")[1] and "updated_at = now()" in text
    assert session.commits == 1


async def test_a_container_template_is_deleted_by_user_and_name(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, containers, FakeSession())

    await containers.delete_user_template(7, "Rules")

    (statement,) = session.statements
    assert sql(statement).startswith("DELETE FROM ")
    assert set(compiled(statement).params.values()) == {7, "Rules"} and session.commits == 1

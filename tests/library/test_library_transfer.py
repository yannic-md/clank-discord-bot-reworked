import json
from typing import Any

import pytest

from core.db.repositories.container_builder.container_template_repository import ContainerTemplateRecord
from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord
from core.discord_api.limits import MAX_IMPORT_BYTES
from core.i18n.translator import translate
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import service
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateKey
from features.misc.builder.library.core.service import ContainerPayload, EmbedPayload
from features.misc.builder.library.operations import transfer
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON
from tests.interactive.screen_support import LANGUAGE
from tests.library_support import FakeLibraryDb, fake_guild, fake_interaction, requester

GUILD = fake_guild(emojis=[])
LINK = {"kind": "link", "label": "Docs", "url": "https://example.com"}
BUTTON = {"kind": "button", "label": "Click", "style": "primary", "config": {"actions": [{"type": "delete_message"}]}}
SELECT = {"kind": "select", "placeholder": "Pick", "options": [{"label": "A", "config": {}}]}


def _embed_record(**fields: Any) -> EmbedTemplateRecord:
    values: dict[str, Any] = {
        "id": 1,
        "user_id": 2,
        "guild_id": 0,
        "name": "Welcome",
        "icon": "👋",
        "content": "Hello",
        "embeds_data": [{"title": "Hi", "description": "There"}],
        "rows_data": [[LINK]],
    }
    values.update(fields)
    return EmbedTemplateRecord(**values)


def _container_record(**fields: Any) -> ContainerTemplateRecord:
    values: dict[str, Any] = {
        "id": 3,
        "user_id": 2,
        "guild_id": 0,
        "name": "Rules",
        "icon": "📜",
        "components_data": [{"kind": "text_display", "content": "Be nice"}],
    }
    values.update(fields)
    return ContainerTemplateRecord(**values)


def _file(**document: Any) -> bytes:
    base: dict[str, Any] = {
        "format": transfer.FORMAT,
        "version": transfer.VERSION,
        "kind": "embed",
        "name": "Imported",
        "icon": "🎉",
        "payload": {"content": "Hi", "embeds": [{"title": "T"}], "rows": []},
    }
    base.update(document)
    return json.dumps(base).encode()


# ------------------------------------------------------------------ export and back


def test_an_embed_template_survives_the_trip_through_a_file() -> None:
    data = transfer.export_template(_embed_record())

    imported = transfer.import_template(data, GUILD)

    assert not isinstance(imported, LibraryError)
    assert (imported.name, imported.icon) == ("Welcome", "👋")
    assert isinstance(imported.payload, EmbedPayload)
    assert imported.payload.content == "Hello"
    assert [(embed["title"], embed["description"]) for embed in imported.payload.embeds] == [("Hi", "There")]
    assert [item["kind"] for row in imported.payload.rows for item in row] == ["link"]
    assert (imported.left_out, imported.dropped) == (0, 0)


def test_a_container_template_survives_the_trip_through_a_file() -> None:
    data = transfer.export_template(_container_record())

    imported = transfer.import_template(data, GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, ContainerPayload)
    assert (
        imported.payload.components[0]["kind"] == "text_display" and imported.payload.components[0]["content"] == "Be nice"
    )


def test_the_file_of_an_export_is_readable_json_in_utf8() -> None:
    document = json.loads(transfer.export_template(_embed_record(name="Grüße")).decode("utf-8"))

    assert document["format"] == transfer.FORMAT and document["name"] == "Grüße" and document["kind"] == "embed"


@pytest.mark.parametrize(
    ("name", "expected"), [("Welcome", "Welcome.json"), ("a/b\\c: d?", "a-b-c--d.json"), ("???", "template.json")]
)
def test_the_file_name_of_an_export_is_safe(name: str, expected: str) -> None:
    assert transfer.export_file_name(_embed_record(name=name)) == expected


# ------------------------------------------------------------------ what an import leaves out


def test_buttons_and_dropdowns_that_run_actions_are_not_imported_but_links_are() -> None:
    rows = [[LINK, BUTTON], [SELECT]]

    imported = transfer.import_template(_file(payload={"content": "Hi", "embeds": [], "rows": rows}), GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, EmbedPayload)
    assert [[item["kind"] for item in row] for row in imported.payload.rows] == [["link"]]
    assert imported.left_out == 2


def test_the_interactive_items_of_a_container_template_are_left_out_wherever_they_sit() -> None:
    components = [
        {"kind": "text_display", "content": "Hi", "button": BUTTON},
        {"kind": "container", "children": [{"kind": "action_row", "items": [LINK, SELECT]}]},
    ]

    imported = transfer.import_template(_file(kind="container", payload={"components": components}), GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, ContainerPayload)
    text, box = imported.payload.components
    inside: Any = box["children"]
    assert "button" not in text and inside[0]["items"][0]["kind"] == "link"
    assert len(inside[0]["items"]) == 1 and imported.left_out == 2


def test_embeds_that_cannot_be_rebuilt_are_skipped_and_counted() -> None:
    payload = {"content": "", "embeds": [{"title": "Fine"}, {"author": "not a dict"}, "junk"], "rows": []}

    imported = transfer.import_template(_file(payload=payload), GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, EmbedPayload)
    assert len(imported.payload.embeds) == 1 and imported.dropped == 2


def test_more_embeds_and_rows_than_a_message_holds_are_cut_off() -> None:
    payload = {"content": "", "embeds": [{"title": str(n)} for n in range(15)], "rows": [[LINK]] * 9 + [[LINK] * 8]}

    imported = transfer.import_template(_file(payload=payload), GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, EmbedPayload)
    assert len(imported.payload.embeds) == 10 and len(imported.payload.rows) == 5


def test_an_icon_that_is_no_emoji_of_this_server_becomes_the_default_one() -> None:
    for icon in ("nope", "<:other:123456>", 5, "x" * 200):
        imported = transfer.import_template(_file(icon=icon), GUILD)
        assert not isinstance(imported, LibraryError)
        assert imported.icon == DEFAULT_TEMPLATE_ICON

    kept = transfer.import_template(_file(icon="🎉"), GUILD)
    assert not isinstance(kept, LibraryError)
    assert kept.icon == "🎉"


def test_a_file_has_no_tags_but_one_from_a_time_that_had_them_still_imports() -> None:
    assert "tags" not in json.loads(transfer.export_template(_embed_record()))

    imported = transfer.import_template(_file(tags=["a", "no!"]), GUILD)

    assert not isinstance(imported, LibraryError)
    assert imported.name == "Imported"


# ------------------------------------------------------------------ what is no template


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"\xff\xfe",
        b"[]",
        b"null",
        json.dumps({"format": "other", "version": 1}).encode(),
        _file(version=99),
        _file(name=""),
        _file(name=5),
        _file(name="x" * 101),
        _file(kind="nonsense"),
        _file(payload="not a dict"),
        b"[" * 100000,
    ],
)
def test_a_file_that_is_no_template_is_refused(data: bytes) -> None:
    assert transfer.import_template(data, GUILD) is LibraryError.IMPORT_INVALID


@pytest.mark.parametrize(
    "document",
    [
        {"payload": {"content": "", "embeds": [], "rows": []}},
        {"payload": {"content": "  ", "embeds": [{"author": "not a dict"}]}},
        {"kind": "container", "payload": {"components": []}},
        {"kind": "container", "payload": {"components": [{"kind": "nonsense"}]}},
        {"kind": "container", "payload": {"components": [{"kind": "text_display", "content": ""}]}},
    ],
)
def test_a_template_with_nothing_usable_in_it_is_refused(document: dict[str, Any]) -> None:
    assert transfer.import_template(_file(**document), GUILD) is LibraryError.IMPORT_EMPTY


def test_a_file_that_is_too_large_is_refused_before_it_is_read() -> None:
    assert transfer.import_template(b" " * (MAX_IMPORT_BYTES + 1), GUILD) is LibraryError.IMPORT_TOO_LARGE


def test_a_container_template_over_the_component_budget_is_cut_down_to_what_fits() -> None:
    components = [{"kind": "text_display", "content": f"T{n}"} for n in range(60)]

    imported = transfer.import_template(_file(kind="container", payload={"components": components}), GUILD)

    assert not isinstance(imported, LibraryError)
    assert isinstance(imported.payload, ContainerPayload)
    assert 0 < len(imported.payload.components) < 60


def test_a_stored_template_tells_whether_it_has_interactive_items() -> None:
    assert not transfer.has_interactive_items(_embed_record())
    assert transfer.has_interactive_items(_embed_record(rows_data=[[LINK, BUTTON]]))
    assert not transfer.has_interactive_items(_container_record())
    assert transfer.has_interactive_items(_container_record(components_data=[{"kind": "action_row", "items": [SELECT]}]))


# ------------------------------------------------------------------ sending the file


async def _entry_of(template: int) -> LibraryEntry:
    """The entry of an embed template of the user, as the library lists it."""
    found = await service.get_entry(requester(), TemplateKey(PayloadKind.EMBED, template))
    assert isinstance(found, LibraryEntry)
    return found


async def test_an_export_answers_with_the_file_in_a_message_only_the_person_sees(library_db: FakeLibraryDb) -> None:
    entry = await _entry_of(library_db.add_embed("Welcome"))
    interaction = fake_interaction()

    problem = await transfer.send_export(interaction, LANGUAGE, requester(), entry)

    assert problem is None
    sent = interaction.response.send_message.await_args
    assert sent.args[0] == translate(LANGUAGE, "builder.library.export.done", name="Welcome")
    assert sent.kwargs["ephemeral"] is True and sent.kwargs["file"].filename == "Welcome.json"
    imported = transfer.import_template(sent.kwargs["file"].fp.read(), GUILD)  # it is what an import takes
    assert not isinstance(imported, LibraryError) and imported.name == "Welcome"


async def test_an_export_of_a_template_that_is_gone_says_why_and_answers_nothing(library_db: FakeLibraryDb) -> None:
    entry = await _entry_of(library_db.add_embed("Welcome"))
    library_db.rows.clear()
    interaction = fake_interaction()

    problem = await transfer.send_export(interaction, LANGUAGE, requester(), entry)

    assert problem is LibraryError.NOT_FOUND
    interaction.response.send_message.assert_not_awaited()  # the caller still has the answer to give

from typing import Any
from unittest.mock import AsyncMock

import pytest

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload, PayloadKind
from features.misc.builder.interactive.persistence import store, template_usage
from features.misc.builder.interactive.persistence.template_usage import InteractiveUsageProvider
from features.misc.builder.library.core.models import LibraryError, TemplateKey
from features.misc.builder.library.operations import usage
from features.misc.builder.library.operations.usage import Snapshot
from tests.interactive.screen_support import LANGUAGE
from tests.library_support import GUILD, FakeLibraryDb, FakeUsageProvider, requester
from tests.shared_support import dicts

EMBED_KEY = lambda template_id: TemplateKey(PayloadKind.EMBED, template_id)  # noqa: E731


class _Provider(FakeUsageProvider):
    """A module that keeps snapshots - the places it knows by their reference."""

    def __init__(self) -> None:
        super().__init__("fake")
        self.places = {"a": "Place A", "b": "Place B"}

    async def describe(self, reference: str, language: SupportedLanguage) -> str | None:
        await super().describe(reference, language)  # (it notes what was asked)
        return self.places.get(reference)

    async def refresh(self, reference: str, key: TemplateKey, snapshot: Snapshot) -> bool:
        await super().refresh(reference, key, snapshot)
        return reference == "a"


@pytest.fixture
def provider() -> Any:
    """A module that keeps snapshots - the places it knows by their reference."""
    fake = _Provider()
    usage.register_provider(fake)
    yield fake
    usage.unregister_provider("fake")


# ------------------------------------------------------------------ the library


@pytest.mark.usefixtures("library_db")
async def test_the_places_that_use_a_template_are_listed_by_what_their_module_says(provider: Any) -> None:
    key = EMBED_KEY(1)
    await usage.record_usage(key, GUILD, "fake", "a")
    await usage.record_usage(key, GUILD, "fake", "a")  # once is enough
    await usage.record_usage(key, GUILD, "fake", "b")

    places = await usage.usages_of(key, LANGUAGE)

    assert [(place.module, place.reference, place.description) for place in places] == [
        ("fake", "a", "Place A"),
        ("fake", "b", "Place B"),
    ]


async def test_a_place_that_is_gone_or_of_a_module_that_nobody_answers_for_is_forgotten(
    library_db: FakeLibraryDb, provider: Any
) -> None:
    key = EMBED_KEY(1)
    await usage.record_usage(key, GUILD, "fake", "a")
    await usage.record_usage(key, GUILD, "fake", "gone")
    await usage.record_usage(key, GUILD, "unknown", "x")

    places = await usage.usages_of(key, LANGUAGE)

    assert [place.reference for place in places] == ["a"]
    assert [(u.module, u.reference) for u in library_db.usages] == [("fake", "a")]


async def test_what_a_place_used_before_is_forgotten_on_request(library_db: FakeLibraryDb) -> None:
    await usage.record_usage(EMBED_KEY(1), GUILD, "fake", "a")
    await usage.record_usage(EMBED_KEY(2), GUILD, "fake", "a")
    await usage.record_usage(EMBED_KEY(2), GUILD, "fake", "b")

    await usage.forget_references("fake", "a")

    assert [(u.template_id, u.reference) for u in library_db.usages] == [(2, "b")]


async def test_a_module_that_reloads_replaces_itself_and_can_leave() -> None:
    first, second = FakeUsageProvider("x"), FakeUsageProvider("x")
    usage.register_provider(first)
    usage.register_provider(second)
    assert usage._PROVIDERS["x"] is second  # noqa: SLF001
    usage.unregister_provider("x")
    usage.unregister_provider("x")  # leaving twice is no harm
    assert "x" not in usage._PROVIDERS  # noqa: SLF001


async def test_the_snapshots_are_refreshed_with_the_template_as_it_is_now(library_db: FakeLibraryDb, provider: Any) -> None:
    template = library_db.add_embed("Welcome", content="Hi", embeds=[{"title": "New"}])
    key = EMBED_KEY(template)
    await usage.record_usage(key, GUILD, "fake", "a")
    await usage.record_usage(key, GUILD, "fake", "b")

    refreshed = await usage.update_everywhere(requester(), key, LANGUAGE)

    assert refreshed == 1  # the module changed one of the two
    assert [reference for reference, _, _ in provider.refreshed] == ["a", "b"]
    assert provider.refreshed[0][2] == Snapshot(PayloadKind.EMBED, "Welcome", "Hi", dicts({"title": "New"}))


async def test_a_container_snapshot_has_no_text_of_its_own(library_db: FakeLibraryDb, provider: Any) -> None:
    template = library_db.add_container("Rules", components=[{"kind": "separator"}])
    key = TemplateKey(PayloadKind.CONTAINER, template)
    await usage.record_usage(key, GUILD, "fake", "a")

    await usage.update_everywhere(requester(), key, LANGUAGE)

    assert provider.refreshed[0][2] == Snapshot(PayloadKind.CONTAINER, "Rules", "", dicts({"kind": "separator"}))


async def test_only_whoever_may_use_a_template_refreshes_its_places(library_db: FakeLibraryDb, provider: Any) -> None:
    template = library_db.add_embed("Theirs", user_id=999)

    assert await usage.update_everywhere(requester(), EMBED_KEY(template), LANGUAGE) is LibraryError.NOT_FOUND
    assert provider.refreshed == []


# ------------------------------------------------------------------ message actions as a module


def _loaded(data: dict[str, Any]) -> MessagePayload:
    """The payload that is read from what is stored."""
    payload = MessagePayload.from_data(data)
    assert payload is not None
    return payload


def _payload(template_id: int | None = 5, kind: PayloadKind = PayloadKind.EMBED) -> MessagePayload:
    return MessagePayload("text", kind, "Welcome", dicts({"title": "x"}), template_id)


def test_a_payload_remembers_which_template_it_is_a_snapshot_of() -> None:
    stored = _payload().to_data()

    assert stored["template_id"] == 5 and MessagePayload.from_data(stored) == _payload()
    assert "template_id" not in MessagePayload("hi").to_data()  # a text is of no template
    assert "template_id" not in _payload(None).to_data()
    assert _loaded({**stored, "template_id": "5"}).template_id is None
    assert _loaded({**stored, "template_id": True}).template_id is None
    old = {key: value for key, value in stored.items() if key != "template_id"}
    assert _loaded(old).template_id is None  # saved before there were ids


def test_the_templates_an_item_keeps_a_snapshot_of_are_found_in_its_buttons_and_options() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="A")
    button.config.actions += [Action(ActionType.REPLY, payload=_payload(5)), Action(ActionType.DM_USER, payload=_payload(5))]
    button.config.actions.append(Action(ActionType.REPLY, payload=MessagePayload("plain")))
    select = library.new_draft(DraftKind.SELECT)
    select.add_option("Red").config.actions.append(Action(ActionType.REPLY, payload=_payload(7, PayloadKind.CONTAINER)))

    assert template_usage.used_templates(button) == [EMBED_KEY(5)]
    assert template_usage.used_templates(select) == [TemplateKey(PayloadKind.CONTAINER, 7)]
    assert template_usage.used_templates(library.new_draft(DraftKind.LINK, label="x")) == []


async def test_storing_an_item_tells_the_library_what_it_uses_and_forgets_what_it_used(library_db: FakeLibraryDb) -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="A")
    button.config.actions.append(Action(ActionType.REPLY, payload=_payload(5)))

    await template_usage.record_item_usages(button, item_id=12, guild_id=GUILD)
    assert [(u.template_id, u.module, u.reference, u.guild_id) for u in library_db.usages] == [
        (5, "interactive", "item:12", GUILD)
    ]

    button.config.actions[:] = [Action(ActionType.REPLY, payload=MessagePayload("plain now"))]
    await template_usage.record_item_usages(button, item_id=12, guild_id=GUILD)
    assert library_db.usages == []


async def test_persisting_items_records_their_usages(library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.interactive.screen_support import make_interaction  # noqa: F401

    monkeypatch.undo()  # these tests want the real hook, which the interactive tests switch off
    library_db.install(monkeypatch)
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(store, "create_item", AsyncMock(return_value=44))
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="A")
    button.config.actions.append(Action(ActionType.REPLY, payload=_payload(5)))

    await store.persist_items(library, [button], guild_id=GUILD, creator_id=2)

    assert [(u.template_id, u.reference) for u in library_db.usages] == [(5, "item:44")]


# ------------------------------------------------------------------ the provider of the message actions


def _record(config: dict[str, object], **fields: Any) -> InteractiveItemRecord:
    values: dict[str, Any] = {
        "id": 12,
        "guild_id": GUILD,
        "creator_id": 2,
        "channel_id": 7,
        "message_id": 8,
        "kind": "button",
        "config_data": config,
    }
    values.update(fields)
    return InteractiveItemRecord(**values)


async def test_the_provider_names_the_message_an_item_sits_on(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = InteractiveUsageProvider()
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=_record({}, kind="select")))

    text = await provider.describe("item:12", LANGUAGE)

    assert text is not None
    assert f"https://discord.com/channels/{GUILD}/7/8" in text
    assert "Dropdown" in text


async def test_an_item_that_is_gone_has_no_description(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=None))

    assert await InteractiveUsageProvider().describe("item:12", LANGUAGE) is None
    assert await InteractiveUsageProvider().describe("garbage", LANGUAGE) is None  # no item 0 either


async def test_an_item_that_is_not_sent_yet_has_no_link(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=_record({}, channel_id=None, message_id=None)))

    assert "—" in str(await InteractiveUsageProvider().describe("item:12", LANGUAGE))


async def test_the_snapshots_of_a_template_are_replaced_wherever_the_config_keeps_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = _payload(5).to_data()
    other = _payload(6).to_data()
    config: dict[str, object] = {
        "actions": [{"type": "reply", "payload": stored}],
        "options": [
            {"key": "o1", "actions": [{"type": "dm_user", "payload": dict(stored)}, {"type": "reply", "payload": other}]}
        ],
        "questions": [],
    }
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=_record(config)))
    update = AsyncMock()
    monkeypatch.setattr(template_usage, "update_item_config", update)
    fresh = Snapshot(PayloadKind.EMBED, "Renamed", "New text", dicts({"title": "New"}))

    assert await InteractiveUsageProvider().refresh("item:12", EMBED_KEY(5), fresh) is True

    saved = update.await_args_list[-1].args[1]
    assert saved["actions"][0]["payload"]["data"] == [{"title": "New"}]
    assert (
        saved["actions"][0]["payload"]["template_name"] == "Renamed" and saved["actions"][0]["payload"]["text"] == "New text"
    )
    assert saved["options"][0]["actions"][0]["payload"]["data"] == [{"title": "New"}]
    assert saved["options"][0]["actions"][1]["payload"] == other  # the snapshot of another template stays


async def test_a_container_snapshot_keeps_the_text_of_its_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = MessagePayload("", PayloadKind.CONTAINER, "Rules", dicts({"kind": "separator"}), 9).to_data()
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=_record({"actions": [{"payload": stored}]})))
    update = AsyncMock()
    monkeypatch.setattr(template_usage, "update_item_config", update)

    await InteractiveUsageProvider().refresh(
        "item:12",
        TemplateKey(PayloadKind.CONTAINER, 9),
        Snapshot(PayloadKind.CONTAINER, "Rules 2", "", dicts({"kind": "x"})),
    )

    assert update.await_args_list[-1].args[1]["actions"][0]["payload"]["text"] == "" and stored["data"] == [
        {"kind": "separator"}
    ]


async def test_an_item_without_a_snapshot_of_the_template_or_gone_is_not_refreshed(monkeypatch: pytest.MonkeyPatch) -> None:
    update = AsyncMock()
    monkeypatch.setattr(template_usage, "update_item_config", update)
    fresh = Snapshot(PayloadKind.EMBED, "N", "", [])
    provider = InteractiveUsageProvider()

    monkeypatch.setattr(
        template_usage, "get_item", AsyncMock(return_value=_record({"actions": [{"payload": _payload(6).to_data()}]}))
    )
    assert await provider.refresh("item:12", EMBED_KEY(5), fresh) is False
    monkeypatch.setattr(template_usage, "get_item", AsyncMock(return_value=None))
    assert await provider.refresh("item:12", EMBED_KEY(5), fresh) is False
    update.assert_not_awaited()


def test_the_refreshed_payload_keeps_what_does_not_come_from_the_template() -> None:
    fresh = Snapshot(PayloadKind.CONTAINER, "N", "", dicts({"kind": "x"}))

    refreshed = template_usage.refreshed_payload(MessagePayload("", PayloadKind.CONTAINER, "O", [], 3), fresh)

    assert (refreshed.template_id, refreshed.template_name, refreshed.data) == (3, "N", [{"kind": "x"}])
    embed = template_usage.refreshed_payload(_payload(), Snapshot(PayloadKind.EMBED, "N", "New", []))
    assert embed.text == "New"

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import HTTPException, Message, NotFound

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.stats import ServerStats
from features.global_chat.message_flow import rebuild as rebuild_module
from features.global_chat.message_flow.lookup import CopyLookup, LookupStatus
from features.global_chat.message_flow.model import ChatAuthor, ReplyPreview
from features.global_chat.message_flow.pipeline import Draft
from features.global_chat.message_flow.rebuild import Rebuilder
from features.global_chat.previews.replies import ReplyResolver
from tests.global_chat.runtime_support import NOW, connect

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


def _http(kind: type[HTTPException]) -> HTTPException:
    return kind(SimpleNamespace(status=403, reason="x"), "x")


def _record(
    message_id: int = 100,
    *,
    author_id: int | None = 5,
    content: str = "hello there",
    status: MessageStatus = MessageStatus.DISTRIBUTED,
    attachments: list[dict[str, Any]] | None = None,
    reply_to_id: int | None = None,
    origin_guild_id: int | None = 1,
) -> MessageRecord:
    return MessageRecord(
        message_id, MessageType.USER, author_id, origin_guild_id, 10, 777, content, attachments, reply_to_id, status, NOW
    )


def _client(users: dict[int, Any] | None = None, fetched: Any = None) -> MagicMock:
    client = MagicMock()
    client.get_user.side_effect = lambda user_id: (users or {}).get(user_id)
    client.fetch_user = (
        AsyncMock(side_effect=fetched) if isinstance(fetched, BaseException) else AsyncMock(return_value=fetched)
    )
    return client


def _user(user_id: int = 5, name: str = "alice", global_name: str | None = "Alice") -> Any:
    avatar = SimpleNamespace(url="https://cdn/alice.png")
    return SimpleNamespace(
        id=user_id,
        name=name,
        global_name=global_name,
        display_avatar=SimpleNamespace(replace=lambda **_: avatar, url=avatar.url),
    )


#
#                                       REBUILDER
#


async def test_a_rebuilt_author_has_their_level() -> None:
    experience = MagicMock()
    experience.level_of.return_value = 30
    cached = Rebuilder(_client({5: _user()}), GuildRegistry(), MagicMock(), experience=experience)
    offline = Rebuilder(_client(), GuildRegistry(), MagicMock(), experience=experience)

    assert (await cached.author(5)).level == 30
    assert (await offline.author(8, fetch=False)).level == 30


async def test_an_author_comes_from_the_cache_or_from_discord_or_is_a_placeholder() -> None:
    cached = Rebuilder(_client({5: _user()}), GuildRegistry(), MagicMock())
    assert await cached.author(5) == ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice")

    fetched = Rebuilder(_client(fetched=_user(6, "bob", None)), GuildRegistry(), MagicMock())
    assert (await fetched.author(6)).name == "bob"  # no global name: the user name

    for error in (NotFound, HTTPException):
        gone = Rebuilder(_client(fetched=_http(error)), GuildRegistry(), MagicMock())
        assert await gone.author(7) == ChatAuthor(7, "?", None)

    client = _client()
    offline = Rebuilder(client, GuildRegistry(), MagicMock())
    assert await offline.author(8, fetch=False) == ChatAuthor(8, "?", None)
    client.fetch_user.assert_not_awaited()


def test_the_quote_of_a_reply_is_the_first_line_of_the_message_or_a_placeholder() -> None:
    preview = Rebuilder.preview
    assert preview(_record(content="**Hi** there\nsecond"), "Alice") == ReplyPreview("Alice", "Hi there", None)
    assert preview(_record(content="", attachments=[{"content_type": "image/png"}]), "Alice").placeholder == "image"
    assert preview(_record(content="", attachments=[{"content_type": "video/mp4"}]), "Alice").placeholder == "attachment"
    assert preview(_record(content="", attachments=[{"filename": "x"}]), "Alice").placeholder == "attachment"
    assert preview(_record(status=MessageStatus.DELETED), "Alice") == ReplyPreview(None, "")


def test_the_media_of_a_stored_message_is_found_by_attachment_or_by_address() -> None:
    record = _record(
        attachments=[
            {"kind": "file", "filename": "a.png", "url": "https://cdn/a.png"},
            {"kind": "url", "filename": "gif", "url": "https://tenor/b.gif"},
            {"kind": "file", "filename": "", "url": ""},
            {"kind": "file", "filename": "c.png", "url": "https://cdn/c.png"},
        ]
    )

    assert Rebuilder.media_urls(record, uploaded_as_attachment=True) == (
        "attachment://a.png",
        "https://tenor/b.gif",
        "attachment://c.png",
    )
    assert Rebuilder.media_urls(record, uploaded_as_attachment=False) == (
        "https://cdn/a.png",
        "https://tenor/b.gif",
        "https://cdn/c.png",
    )
    assert Rebuilder.media_urls(_record(attachments=None), uploaded_as_attachment=True) == ()


def test_an_edit_finds_the_media_of_its_links_anew_but_keeps_the_stickers() -> None:
    record = _record(
        attachments=[
            {"kind": "url", "source": "link", "url": "https://cdn.example/a.png"},
            {"kind": "url", "source": "sticker", "url": "https://cdn.example/s.png"},
        ]
    )

    assert Rebuilder.media_urls(record, uploaded_as_attachment=True) == ("https://cdn.example/s.png",)
    assert Rebuilder.media_urls(record, uploaded_as_attachment=False) == (
        "https://cdn.example/a.png",
        "https://cdn.example/s.png",
    )


# noinspection PyUnresolvedReferences
async def test_a_message_is_rebuilt_with_its_server_its_media_and_the_quote_of_its_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = GuildRegistry()
    connect(SimpleNamespace(registry=registry), 1, 10)
    stats = MagicMock()
    stats.get.return_value = ServerStats(1, "Home", None, 5, 1, None)
    parent = _record(99, author_id=6, content="the question")
    monkeypatch.setattr(rebuild_module, "get_message", AsyncMock(return_value=parent))
    rebuilder = Rebuilder(_client({5: _user(), 6: _user(6, "bob", "Bob")}), registry, stats)
    record = _record(reply_to_id=99, attachments=[{"kind": "file", "filename": "a.png"}])

    chat = await rebuilder.chat(record, content="new", for_edit=True, with_reply=True)

    assert (chat.content, chat.origin, chat.invite_url) == (
        "new",
        stats.get.return_value,
        "https://discord.gg/abc",
    )
    assert chat.reply == ReplyPreview("Bob", "the question", None)
    assert chat.media_urls == ("attachment://a.png",)


# noinspection PyUnresolvedReferences
async def test_a_message_without_reply_parent_or_author_is_rebuilt_with_what_there_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uncounted = MagicMock(get=MagicMock(return_value=None))
    rebuilder = Rebuilder(_client({5: _user()}), GuildRegistry(), uncounted)
    monkeypatch.setattr(rebuild_module, "get_message", AsyncMock(return_value=None))

    plain = await rebuilder.chat(_record(origin_guild_id=None), with_reply=True)
    assert (plain.reply, plain.origin, plain.invite_url, plain.content) == (None, None, None, "hello there")

    gone = await rebuilder.chat(_record(reply_to_id=99), with_reply=True)
    assert gone.reply == ReplyPreview(None, "")

    monkeypatch.setattr(rebuild_module, "get_message", AsyncMock(return_value=_record(99, author_id=None)))
    system = await rebuilder.chat(_record(reply_to_id=99), with_reply=True)
    assert system.reply is not None
    assert system.reply.author_name == "?"


#
#                                       RESOLVING A REPLY
#


def _resolver(lookup: CopyLookup, *, author: str = "Bob") -> ReplyResolver:
    store = MagicMock()
    store.message_by_copy = AsyncMock(return_value=lookup)
    rebuilder = Rebuilder(_client({6: _user(6, author.lower(), author)}), GuildRegistry(), MagicMock())
    return ReplyResolver(store, rebuilder)


def _message(*, message_id: int | None = 555, resolved: Any = None) -> Any:
    reference = SimpleNamespace(message_id=message_id, resolved=resolved) if message_id is not None else None
    return SimpleNamespace(reference=reference)


async def test_a_message_that_answers_nothing_has_no_quote() -> None:
    resolver = _resolver(CopyLookup(LookupStatus.UNKNOWN))

    for message in (SimpleNamespace(reference=None), _message(message_id=None)):
        draft = Draft("hi")
        await resolver.step(message, connect(SimpleNamespace(registry=GuildRegistry())), draft)  # type: ignore[arg-type]
        assert (draft.reply, draft.reply_to_id) == (None, None)

    store: Any = resolver._store
    store.message_by_copy.assert_not_awaited()


async def test_an_answer_to_something_that_is_no_chat_message_has_no_quote() -> None:
    resolver = _resolver(CopyLookup(LookupStatus.UNKNOWN))
    draft = Draft("hi")

    await resolver.step(_message(), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert (draft.reply, draft.reply_to_id) == (None, None)


async def test_an_answer_to_a_message_that_is_too_old_says_it_is_gone() -> None:
    resolver = _resolver(CopyLookup(LookupStatus.TOO_OLD))
    draft = Draft("hi")

    await resolver.step(_message(), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert draft.reply == ReplyPreview(None, "")
    assert draft.reply_to_id is None


async def test_an_answer_quotes_the_message_and_remembers_which_it_answers() -> None:
    parent = _record(99, author_id=6, content="what do you think?")
    resolver = _resolver(CopyLookup(LookupStatus.FOUND, parent))
    draft = Draft("hi")

    await resolver.step(_message(), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert draft.reply == ReplyPreview("Bob", "what do you think?", None)
    assert draft.reply_to_id == 99


async def test_the_name_in_the_quote_is_the_name_of_the_user_not_the_one_of_the_webhook_that_wrote_the_copy() -> None:
    parent = _record(99, author_id=6)
    resolver = _resolver(CopyLookup(LookupStatus.FOUND, parent))
    copy = MagicMock(spec=Message)
    copy.author = cast(Any, SimpleNamespace(name="Clank's Global-Chat"))  # (the author of a copy is the webhook)
    draft = Draft("hi")

    await resolver.step(_message(resolved=copy), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert draft.reply is not None
    assert draft.reply.author_name == "Bob"


async def test_an_answer_to_a_deleted_message_shows_it_gone() -> None:
    parent = _record(99, status=MessageStatus.DELETED)
    resolver = _resolver(CopyLookup(LookupStatus.FOUND, parent))
    draft = Draft("hi")

    await resolver.step(_message(), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert draft.reply == ReplyPreview(None, "")
    assert draft.reply_to_id == 99


async def test_an_answer_to_a_message_of_the_system_is_quoted_with_the_name_of_the_chat() -> None:
    parent = _record(99, author_id=None, content="Welcome!")
    resolver = _resolver(CopyLookup(LookupStatus.FOUND, parent))
    draft = Draft("hi")

    await resolver.step(_message(), connect(SimpleNamespace(registry=GuildRegistry())), draft)

    assert draft.reply == ReplyPreview("Global-Chat", "Welcome!", None)

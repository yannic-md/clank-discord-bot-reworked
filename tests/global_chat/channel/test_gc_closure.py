import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import AllowedMentions, Colour, Forbidden, HTTPException, NotFound, SeparatorSpacing
from discord.ui import Separator

from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel import closure as closure_module
from features.global_chat.channel.closure import (
    ClosureError,
    ClosureProblem,
    announce_lock,
    announce_unlock,
    closing_until,
    closure_text,
    lock_view,
    opening_at,
    overwrites_lock,
    parse_duration,
    post_view,
    unlock_view,
    unpin_lock_message,
    when_text,
)
from features.global_chat.config import LOCK_ACCENT_COLOUR, UNLOCK_ACCENT_COLOUR
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
ACTOR: Any = SimpleNamespace(mention="<@42>", id=42)
OPENS = datetime(2026, 12, 7, 14, 0)
RELATIVE = f"<t:{int(OPENS.replace(tzinfo=UTC).timestamp())}:R>"
WHEN = when_text(OPENS)


#
#                                       HOW LONG
#


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30m", timedelta(minutes=30)),
        ("2h", timedelta(hours=2)),
        ("1d", timedelta(days=1)),
        ("1w", timedelta(weeks=1)),
        ("1d 12h", timedelta(days=1, hours=12)),
        ("1d12h", timedelta(days=1, hours=12)),
        ("1h und 30min", timedelta(hours=1, minutes=30)),
        ("1h and 30 minutes", timedelta(hours=1, minutes=30)),
        ("2 Stunden", timedelta(hours=2)),
        ("3 Tage", timedelta(days=3)),
        ("2 Wochen", timedelta(weeks=2)),
        ("1,5 days", timedelta(days=1, hours=12)),
        ("1.5h", timedelta(hours=1, minutes=30)),
        ("  2H  ", timedelta(hours=2)),
    ],
)
def test_a_duration_can_be_written_in_german_and_english_in_one_or_more_parts(text: str, expected: timedelta) -> None:
    assert parse_duration(text) == expected


@pytest.mark.parametrize("text", ["", "30", "soon", "2x", "2h foo", "0m", "h", "in 2h", "18:00"])
def test_what_is_no_duration_is_refused(text: str) -> None:
    with pytest.raises(ClosureError) as error:
        parse_duration(text)

    assert error.value.problem is ClosureProblem.UNREADABLE_DURATION


def test_a_chat_is_closed_for_at_least_a_minute_and_at_most_the_limit() -> None:
    assert closing_until("2h", NOW) == NOW + timedelta(hours=2)
    assert closing_until("1m", NOW) == NOW + timedelta(minutes=1)
    assert closing_until("30d", NOW) == NOW + timedelta(days=30)

    for text, problem in (
        ("0,5m", ClosureProblem.TOO_SOON),
        ("31d", ClosureProblem.TOO_FAR),
        ("x", ClosureProblem.UNREADABLE_DURATION),
    ):
        with pytest.raises(ClosureError) as error:
            closing_until(text, NOW)
        assert error.value.problem is problem


#
#                                       WHEN
#


def test_a_time_can_be_a_duration_from_now() -> None:
    assert opening_at("2h", NOW) == NOW + timedelta(hours=2)
    assert opening_at("1d 12h", NOW) == NOW + timedelta(days=1, hours=12)


# noinspection PyUnresolvedReferences
def test_a_time_can_be_a_date_in_german_time_and_is_given_in_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    assert opening_at("20.12.2026 18:00", NOW) == datetime(2026, 12, 20, 17, 0)  # (Berlin is an hour ahead in winter)

    monkeypatch.setattr(closure_module, "convert_to_datetime", lambda text: datetime(2026, 12, 8, 9, 0, tzinfo=UTC))
    assert opening_at("tomorrow morning", NOW) == datetime(2026, 12, 8, 9, 0)


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize(
    ("converted", "problem"),
    [
        (datetime(2026, 12, 7, 11, 0, tzinfo=UTC), ClosureProblem.TOO_SOON),  # in the past
        (datetime(2026, 12, 7, 12, 0, 30, tzinfo=UTC), ClosureProblem.TOO_SOON),  # less than a minute
        (datetime(2027, 3, 1, tzinfo=UTC), ClosureProblem.TOO_FAR),
    ],
)
def test_a_time_has_to_be_ahead_but_not_too_far(
    monkeypatch: pytest.MonkeyPatch, converted: datetime, problem: ClosureProblem
) -> None:
    monkeypatch.setattr(closure_module, "convert_to_datetime", lambda text: converted)

    with pytest.raises(ClosureError) as error:
        opening_at("some time", NOW)

    assert error.value.problem is problem


# noinspection PyUnresolvedReferences
def test_a_time_that_cannot_be_read_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreadable(text: str) -> datetime:
        raise ValueError(text)

    monkeypatch.setattr(closure_module, "convert_to_datetime", unreadable)

    with pytest.raises(ClosureError) as error:
        opening_at("nonsense", NOW)

    assert error.value.problem is ClosureProblem.UNREADABLE_TIME
    assert str(error.value) == "invalid_time"


#
#                                       WHAT IS SAID
#


def test_a_moment_is_shown_as_discord_does_in_the_time_zone_of_the_reader() -> None:
    epoch = int(datetime(2026, 12, 7, 14, 0, tzinfo=UTC).timestamp())

    assert when_text(datetime(2026, 12, 7, 14, 0)) == f"<t:{epoch}:F> (<t:{epoch}:R>)"


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
def test_a_text_names_when_the_chat_opens_and_the_reason(language: SupportedLanguage) -> None:
    until = datetime(2026, 12, 7, 14, 0)

    plain = closure_text(language, "global_chat.setup.close.success")
    timed = closure_text(language, "global_chat.setup.close.success_until", until=until, reason="Maintenance")

    assert plain == translate(language, "global_chat.setup.close.success", reason="")  # nothing is added
    assert when_text(until) in timed
    assert "`Maintenance`" in timed  # (in the sentence, not below it)
    assert "\n" not in timed
    assert "{" not in timed and "global_chat." not in timed


@pytest.mark.parametrize(
    ("language", "key", "expected"),
    [
        (
            GERMAN,
            "close.success",
            "› `🔒` - Der Global-Chat dieses Servers ist **geschlossen** mit der Begründung `Wartung`. "
            "Öffne ihn wieder über `/global-chat-setup`.",
        ),
        (
            GERMAN,
            "close.success_until",
            f"› `🔒` - Der Global-Chat dieses Servers ist **geschlossen** mit der Begründung `Wartung` und öffnet {WHEN} "
            "automatisch wieder. Du kannst ihn auch früher über `/global-chat-setup` öffnen.",
        ),
        (
            GERMAN,
            "open.scheduled",
            "› `🕒` - **Öffnung geplant:** Der Global-Chat dieses Servers bleibt **geschlossen** mit der Begründung "
            f"`Wartung` und öffnet {WHEN} automatisch.",
        ),
        (
            GERMAN,
            "open.success",
            "› `🔓` - Der Global-Chat dieses Servers ist wieder **geöffnet** mit der Begründung `Wartung`.",
        ),
        (
            ENGLISH,
            "close.success",
            "› `🔒` - The Global-Chat of this server is **closed** with the reason `Wartung`. "
            "Open it again with `/global-chat-setup`.",
        ),
        (
            ENGLISH,
            "close.success_until",
            f"› `🔒` - The Global-Chat of this server is **closed** with the reason `Wartung` and opens again by itself "
            f"{WHEN}. You can also open it earlier with `/global-chat-setup`.",
        ),
        (
            ENGLISH,
            "open.scheduled",
            "› `🕒` - **Opening Scheduled:** The Global-Chat of this server stays **closed** with the reason `Wartung` "
            f"and opens by itself {WHEN}.",
        ),
        (
            ENGLISH,
            "open.success",
            "› `🔓` - The Global-Chat of this server is **open** again with the reason `Wartung`.",
        ),
    ],
)
def test_the_reason_is_part_of_the_sentence_of_every_answer(language: SupportedLanguage, key: str, expected: str) -> None:
    assert closure_text(language, f"global_chat.setup.{key}", until=OPENS, reason="Wartung") == expected


def test_what_an_admin_typed_cannot_end_the_code_it_is_shown_in_in_an_answer() -> None:
    assert "`a'b`" in closure_text(GERMAN, "global_chat.setup.close.success", reason="a`b")


#
#                                       THE MESSAGES
#


def _parts(view: Any) -> tuple[Any, str, Separator, str]:
    (container,) = view.children
    title, separator, body = container.children
    return container, title.content, separator, body.content


def test_the_lock_message_is_built_as_the_template_says() -> None:
    container, title, separator, body = _parts(lock_view(GERMAN, ACTOR, reason="Wartung", until=OPENS))

    assert container.accent_colour == Colour(LOCK_ACCENT_COLOUR) == Colour(0xEE5253)
    assert title == "## <a:PointRed:877997715735314522> 🗴 Der Global-Chat wurde gesperrt!"
    assert (separator.visible, separator.spacing) == (True, SeparatorSpacing.large)
    assert body == (
        "<:arrow2:893217987396513853> Der Global-Chat auf diesem Discord-Server wurde von <@42> (`42`) gesperrt. "
        "Alle Nachrichten die in den Chat geschrieben werden, werden währenddessen **nicht** an alle anderen "
        "Global-Chats weitergeleitet.\n"
        "\n"
        "┏`✏️` › **Begründung:** `Wartung`\n"
        f"┗`🔓` › Der Global-Chat wird **wieder geöffnet** {RELATIVE}."
    )


def test_a_lock_without_a_time_says_when_it_ends_in_the_words_of_the_template() -> None:
    body = _parts(lock_view(GERMAN, ACTOR, reason="Wartung", until=None))[3]

    assert body.endswith(
        "┏`✏️` › **Begründung:** `Wartung`\n"
        "┗`🔓` › Der Global-Chat wird wieder geöffnet, sobald ein Teamler die Situation geklärt hat."
    )


@pytest.mark.parametrize(
    ("language", "line"),
    [
        (GERMAN, "┏`✏️` › **Begründung:** `Kein Grund angegeben`\n┗"),
        (ENGLISH, "┏`✏️` › **Reason:** `No reason given`\n┗"),
    ],
)
@pytest.mark.parametrize("reason", [None, ""])
def test_a_lock_always_has_a_line_for_the_reason(language: SupportedLanguage, line: str, reason: str | None) -> None:
    for until in (None, OPENS):
        assert line in _parts(lock_view(language, ACTOR, reason=reason, until=until))[3]


@pytest.mark.parametrize(
    ("language", "sentence"),
    [
        (
            GERMAN,
            " Alle Nachrichten die in den Chat geschrieben werden, werden währenddessen **nicht** an alle anderen "
            "Global-Chats weitergeleitet.",
        ),
        (ENGLISH, " All messages written in the chat are **not** forwarded to all other Global-Chats in the meantime."),
    ],
)
def test_the_lock_message_says_in_a_second_sentence_that_nothing_is_passed_on_meanwhile(
    language: SupportedLanguage, sentence: str
) -> None:
    first_paragraph = _parts(lock_view(language, ACTOR, reason=None, until=None))[3].split("\n")[0]

    assert first_paragraph.endswith(f"(`42`) gesperrt.{sentence}") or first_paragraph.endswith(f"(`42`).{sentence}")


def test_what_an_admin_typed_cannot_end_the_code_it_is_shown_in() -> None:
    body = _parts(lock_view(ENGLISH, ACTOR, reason="a`b @everyone", until=None))[3]

    assert "**Reason:** `a'b @everyone`" in body


def test_the_unlock_message_keeps_the_style_in_green_and_says_only_one_sentence_by_itself() -> None:
    container, title, separator, body = _parts(unlock_view(GERMAN, None, reason=None))

    assert container.accent_colour == Colour(UNLOCK_ACCENT_COLOUR) == Colour(0x10AC84)
    assert title == "## <a:PointGreen:869023627201368156> 🗴 Der Global-Chat wurde entsperrt!"
    assert (separator.visible, separator.spacing) == (True, SeparatorSpacing.large)
    assert body == (
        "<:arrow2:893217987396513853> Der Global-Chat auf diesem Discord-Server ist nun wieder für alle Mitglieder "
        "freigegeben und wird mit allen neuen Nachrichten aus anderen Discord-Servern versorgt.\n"
        "\n"
        "┏`✏️` › **Begründung:** `Kein Grund angegeben`\n"  # (nobody gave one: the line is there all the same)
        "┗`🔓` › Der Global-Chat wurde **automatisch wieder geöffnet**."
    )


def test_the_unlock_message_names_the_team_member_who_lifted_the_lock_and_always_has_the_reason_line() -> None:
    plain = _parts(unlock_view(GERMAN, ACTOR, reason=None))[3]
    reasoned = _parts(unlock_view(GERMAN, ACTOR, reason="Alles geklärt"))[3]

    assert plain.endswith(
        "\n\n┏`✏️` › **Begründung:** `Kein Grund angegeben`\n"
        "┗`🔓` › Der Global-Chat wurde von dem Teammitglied <@42> (`42`) **wieder aufgehoben**."
    )
    assert reasoned.endswith(
        "\n\n┏`✏️` › **Begründung:** `Alles geklärt`\n"
        "┗`🔓` › Der Global-Chat wurde von dem Teammitglied <@42> (`42`) **wieder aufgehoben**."
    )


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
def test_every_text_of_the_messages_exists_in_both_languages(language: SupportedLanguage) -> None:
    texts = [
        _parts(lock_view(language, ACTOR, reason="Why", until=OPENS))[3],
        _parts(lock_view(language, ACTOR, reason=None, until=None))[3],
        _parts(unlock_view(language, None, reason=None))[3],
        _parts(unlock_view(language, ACTOR, reason="Why"))[3],
    ]
    titles = [
        _parts(lock_view(language, ACTOR, reason=None, until=None))[1],
        _parts(unlock_view(language, None, reason=None))[1],
    ]

    assert all("global_chat." not in text and "{" not in text for text in [*texts, *titles])


#
#                                       POSTING AND PINNING
#


class Channel:
    """A chat channel whose messages can be posted, pinned and unpinned - in the order it happened."""

    def __init__(
        self,
        *,
        pin_error: Exception | None = None,
        unpin_error: Exception | None = None,
        edit_error: Exception | None = None,
    ) -> None:
        self.events: list[str] = []
        self.edited: list[tuple[int, dict[str, Any]]] = []
        self.edit_error = edit_error
        self.message = SimpleNamespace(id=222, pin=AsyncMock(side_effect=self._pin(pin_error)))
        self.send = AsyncMock(return_value=self.message)
        self.unpin_error = unpin_error
        self.get_partial_message = MagicMock(side_effect=self._partial)

    def _pin(self, error: Exception | None) -> Any:
        async def pin(**_: Any) -> None:
            self.events.append("pin new")
            if error is not None:
                raise error

        return pin

    def _partial(self, message_id: int) -> SimpleNamespace:
        async def unpin(**_: Any) -> None:
            self.events.append(f"unpin {message_id}")
            if self.unpin_error is not None:
                raise self.unpin_error

        async def edit(**fields: Any) -> None:
            self.events.append(f"edit {message_id}")
            self.edited.append((message_id, fields))
            if self.edit_error is not None:
                raise self.edit_error

        return SimpleNamespace(unpin=unpin, edit=edit)


def _error(kind: type[HTTPException]) -> HTTPException:
    return kind(SimpleNamespace(status=403, reason="x"), "no")


async def test_a_message_is_posted_in_the_chat_channel_without_pinging_anybody() -> None:
    config = connect(make_runtime(), 1, 10)
    channel = Channel()
    client = MagicMock()
    client.get_channel.return_value = channel
    view = unlock_view(GERMAN, None, reason=None)

    posted: object = await post_view(client, config, view)

    assert posted is channel.message

    client.get_channel.assert_called_once_with(10)
    call = last_await(channel.send)
    assert call.kwargs["view"] is view
    assert call.kwargs["allowed_mentions"].to_dict() == AllowedMentions.none().to_dict()


@pytest.mark.parametrize("channel", [None, object()])
async def test_there_is_no_message_where_there_is_no_channel_to_write_in(channel: object) -> None:
    client = MagicMock()
    client.get_channel.return_value = channel

    assert await post_view(client, connect(make_runtime(), 1, 10), unlock_view(GERMAN, None, reason=None)) is None


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_a_message_the_bot_may_not_write_is_only_logged(
    error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    channel = Channel()
    channel.send.side_effect = _error(error)
    client = MagicMock()
    client.get_channel.return_value = channel

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await post_view(client, connect(make_runtime(), 1, 10), unlock_view(GERMAN, None, reason=None)) is None

    assert "Could not post a notice in the Global-Chat channel of server 1" in caplog.text


def _closed(runtime: Any, message_id: int | None = 111) -> Any:
    connect(runtime, 1, 10, language=ENGLISH)
    return runtime.registry.set_status(
        1, GuildStatus.CLOSED, closed_until=OPENS, closed_reason="Why", closed_message_id=message_id
    )


# noinspection PyUnresolvedReferences
async def test_a_new_lock_message_is_pinned_and_remembered_and_the_earlier_one_is_unpinned_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    stored = AsyncMock()
    monkeypatch.setattr(closure_module, "set_guild_closed_message", stored)
    channel = Channel(edit_error=_error(NotFound))  # (the earlier one cannot be changed, e.g. somebody deleted it)
    client = MagicMock()
    client.get_channel.return_value = channel

    await announce_lock(client, runtime.registry, config, ACTOR, "Why")

    assert channel.events == ["edit 111", "unpin 111", "pin new"]  # (so the channel never has more pins than it needs)
    body = last_await(channel.send).kwargs["view"].children[0].children[2].content
    assert body.endswith(f"┏`✏️` › **Reason:** `Why`\n┗`🔓` › The Global-Chat will **open again** {RELATIVE}.")
    stored.assert_awaited_once_with(1, 222)
    assert runtime.registry.get(1).closed_message_id == 222


# noinspection PyUnresolvedReferences
async def test_a_first_lock_message_has_nothing_to_unpin(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = make_runtime()
    config = _closed(runtime, None)
    monkeypatch.setattr(closure_module, "set_guild_closed_message", AsyncMock())
    channel = Channel()
    client = MagicMock()
    client.get_channel.return_value = channel

    await announce_lock(client, runtime.registry, config, ACTOR, None)

    assert channel.events == ["pin new"]


# noinspection PyUnresolvedReferences
async def test_a_lock_message_that_could_not_be_posted_is_not_pinned_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    stored = AsyncMock()
    monkeypatch.setattr(closure_module, "set_guild_closed_message", stored)
    client = MagicMock()
    client.get_channel.return_value = None

    await announce_lock(client, runtime.registry, config, ACTOR, None)

    stored.assert_not_awaited()
    assert runtime.registry.get(1).closed_message_id == 111


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_a_lock_message_that_cannot_be_pinned_is_forgotten_not_unpinned_later(
    monkeypatch: pytest.MonkeyPatch, error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, None)
    stored = AsyncMock()
    monkeypatch.setattr(closure_module, "set_guild_closed_message", stored)
    channel = Channel(pin_error=_error(error))
    client = MagicMock()
    client.get_channel.return_value = channel

    with caplog.at_level(logging.INFO, logger="discord"):
        await announce_lock(client, runtime.registry, config, ACTOR, None)

    assert "Could not pin the lock message in the Global-Chat channel of server 1" in caplog.text
    stored.assert_awaited_once_with(1, None)
    assert runtime.registry.get(1).closed_message_id is None


async def test_the_unlock_message_is_posted_in_the_language_of_the_server() -> None:
    config = connect(make_runtime(), 1, 10, language=ENGLISH)
    channel = Channel()
    client = MagicMock()
    client.get_channel.return_value = channel

    await announce_unlock(client, config, None, None)

    view = last_await(channel.send).kwargs["view"]
    assert _parts(view)[1] == translate(ENGLISH, "global_chat.lock.unlocked.title")
    channel.message.pin.assert_not_awaited()  # (only the lock is pinned)


async def test_the_lock_message_is_unpinned_when_the_chat_opens() -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    channel = Channel()
    client = MagicMock()
    client.get_channel.return_value = channel

    await unpin_lock_message(client, config)

    assert channel.events == ["unpin 111"]
    channel.get_partial_message.assert_called_once_with(111)


async def test_there_is_nothing_to_unpin_without_a_lock_message_or_a_channel() -> None:
    runtime = make_runtime()
    client = MagicMock()

    await unpin_lock_message(client, _closed(runtime, None))
    client.get_channel.assert_not_called()

    for channel in (None, object()):
        client.get_channel.return_value = channel
        await unpin_lock_message(client, _closed(runtime, 111))


@pytest.mark.parametrize("error", [NotFound, Forbidden, HTTPException])
async def test_a_lock_message_that_cannot_be_unpinned_is_only_logged(
    error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    channel = Channel(unpin_error=_error(error))
    client = MagicMock()
    client.get_channel.return_value = channel

    with caplog.at_level(logging.INFO, logger="discord"):
        await unpin_lock_message(client, _closed(make_runtime(), 111))

    assert "Could not unpin the lock message in the Global-Chat channel of server 1" in caplog.text


#
#                                       CHANGING THE LOCK MESSAGE
#


# noinspection PyUnresolvedReferences
async def test_a_lock_that_is_changed_is_shown_in_the_message_that_is_pinned_already(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    stored = AsyncMock()
    monkeypatch.setattr(closure_module, "set_guild_closed_message", stored)
    channel = Channel()
    client = MagicMock()
    client.get_channel.return_value = channel

    await announce_lock(client, runtime.registry, config, ACTOR, "New reason")

    assert channel.events == ["edit 111"]  # not posted again, not pinned again, nothing unpinned
    channel.send.assert_not_awaited()
    ((message_id, fields),) = channel.edited
    assert message_id == 111
    assert fields["allowed_mentions"].to_dict() == AllowedMentions.none().to_dict()
    body = fields["view"].children[0].children[2].content
    assert "<@42>" in body  # (locked by the one who changed it)
    assert "**Reason:** `New reason`" in body
    assert RELATIVE in body
    stored.assert_not_awaited()
    assert runtime.registry.get(1).closed_message_id == 111


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("error", [NotFound, Forbidden, HTTPException])
async def test_a_lock_message_that_cannot_be_changed_is_replaced_by_a_new_one(
    monkeypatch: pytest.MonkeyPatch, error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    monkeypatch.setattr(closure_module, "set_guild_closed_message", AsyncMock())
    channel = Channel(edit_error=_error(error))
    client = MagicMock()
    client.get_channel.return_value = channel

    with caplog.at_level(logging.INFO, logger="discord"):
        await announce_lock(client, runtime.registry, config, ACTOR, "Why")

    assert "Could not edit the lock message in the Global-Chat channel of server 1" in caplog.text
    assert channel.events == ["edit 111", "unpin 111", "pin new"]
    assert runtime.registry.get(1).closed_message_id == 222


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("channel", [None, object()])
async def test_a_lock_message_in_a_channel_the_bot_cannot_reach_is_not_changed(
    monkeypatch: pytest.MonkeyPatch, channel: object
) -> None:
    runtime = make_runtime()
    config = _closed(runtime, 111)
    stored = AsyncMock()
    monkeypatch.setattr(closure_module, "set_guild_closed_message", stored)
    client = MagicMock()
    client.get_channel.return_value = channel

    await announce_lock(client, runtime.registry, config, ACTOR, "Why")

    stored.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "opened", "until", "reason", "replaced"),
    [
        (GuildStatus.CLOSED, False, OPENS, None, True),  # closing again with a new time ...
        (GuildStatus.CLOSED, False, None, "New reason", True),  # ... or a new reason
        (GuildStatus.CLOSED, False, OPENS, "New reason", True),
        (GuildStatus.CLOSED, False, None, None, False),  # nothing new: nothing is replaced
        (GuildStatus.CLOSED, True, OPENS, None, True),  # opening at a time replaces the time
        (GuildStatus.CLOSED, True, None, "Reason", False),  # opening at once ends the lock
        (GuildStatus.CLOSED, True, None, None, False),
        (GuildStatus.ACTIVE, False, OPENS, "Reason", False),  # nothing to replace
        (GuildStatus.ACTIVE, True, OPENS, None, False),
        (GuildStatus.BROKEN, False, OPENS, "Reason", False),
    ],
)
def test_it_is_known_whether_what_an_admin_asks_for_replaces_a_lock(
    status: GuildStatus, opened: bool, until: datetime | None, reason: str | None, replaced: bool
) -> None:
    runtime = make_runtime()
    connect(runtime, 1, 10)
    config = runtime.registry.set_status(1, status, closed_until=OPENS, closed_reason="Old")

    assert overwrites_lock(config, opened=opened, until=until, reason=reason) is replaced

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from features.global_chat.config import MESSAGE_MAX_LENGTH
from features.global_chat.entrypoints import messages as messages_module
from features.global_chat.entrypoints.messages import GlobalChatMessages
from features.global_chat.safety.cooldown import MessageCooldowns
from features.global_chat.safety.guards import (
    CooldownGuard,
    Verdict,
    content_guard,
    is_prefix_command,
    length_guard,
    prefix_command_guard,
)
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import ManualClock, last_await
from tests.global_chat.runtime_support import connect, make_runtime


async def test_a_user_who_wrote_lately_has_to_wait_and_is_told_how_long() -> None:
    clock = ManualClock()
    guard = CooldownGuard(MessageCooldowns(3.0, 0.0, clock))
    config = connect(make_runtime())

    assert await guard(make_message(), config) is None
    verdict = await guard(make_message(), config)

    assert verdict == Verdict("cooldown", {"seconds": 3})
    clock.advance(2.6)
    assert await guard(make_message(), config) == Verdict("cooldown", {"seconds": 1})  # shown as a whole second at least


async def test_a_rank_can_shorten_the_cooldown_and_the_team_has_none() -> None:
    clock = ManualClock()
    guard = CooldownGuard(MessageCooldowns(10.0, 0.0, clock), user_factor=lambda user_id: 0.5 if user_id == 5 else 1.0)
    guard.exempt.add(7)
    config = connect(make_runtime())

    await guard(make_message(author_id=5), config)
    await guard(make_message(author_id=6), config)
    clock.advance(0)
    ranked, plain = await guard(make_message(author_id=5), config), await guard(make_message(author_id=6), config)

    assert ranked == Verdict("cooldown", {"seconds": 5})
    assert plain == Verdict("cooldown", {"seconds": 10})
    for _ in range(3):
        assert await guard(make_message(author_id=7), config) is None


@pytest.mark.parametrize(
    ("fields", "hint"),
    [
        ({"poll": object()}, "poll"),
        ({"content": "   "}, "empty"),
        ({"content": "hello"}, None),
        ({"content": "", "attachments": [object()]}, None),
        ({"content": "", "stickers": [object()]}, None),
    ],
)
async def test_what_a_webhook_cannot_send_is_stopped(fields: dict[str, object], hint: str | None) -> None:
    verdict = await content_guard(make_message(**fields), connect(make_runtime()))  # type: ignore[arg-type]

    assert (verdict.hint_key if verdict else None) == hint


@pytest.mark.parametrize(
    "text",
    [
        ".help",
        "!ping",
        "?help",
        "$balance",
        "-play despacito",
        ">play x",
        ",ban someone",
        ";help",
        "%rank",
        "&info",
        "+rep",
        "!HELP",
    ],
)
def test_the_command_of_a_bot_with_a_prefix_is_known(text: str) -> None:
    assert is_prefix_command(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "?",  # only question marks or dots are a message like any other
        "???",
        "!?!?",
        ".",
        "..",
        "...",
        "?!",
        "$$$",
        "! hello",  # a symbol with a space behind it
        ". hello",
        "...hello",
        "?!hello",
        "$5",  # a number
        "-5",
        "+1",
        "!1",
        ";D",  # a face
        ">w<",
        "-w-",
        "-_-",
        ">:D",
        "hello .help",  # not at the start
        "hello",
        "",
        ":smile:",  # what means something in a message of its own
        "@everyone",
        "<@123> hi",
        "# title",
        "*bold*",
        "~hi",
        "/shrug",
    ],
)
def test_what_only_looks_a_little_like_a_command_is_a_message(text: str) -> None:
    assert is_prefix_command(text) is False


async def test_the_command_of_another_bot_is_not_passed_on_but_left_alone() -> None:
    config = connect(make_runtime())

    verdict = await prefix_command_guard(make_message(content=".help"), config)

    assert verdict == Verdict(keep_message=True)  # not deleted, and no hint
    assert await prefix_command_guard(make_message(content="???"), config) is None
    assert await prefix_command_guard(make_message(content="..."), config) is None


async def test_a_message_that_is_too_long_is_not_passed_on_but_stays_in_the_channel() -> None:
    config = connect(make_runtime())

    assert await length_guard(make_message(content="x" * MESSAGE_MAX_LENGTH), config) is None  # exactly the limit is fine
    assert (
        await length_guard(make_message(content="  " + "x" * MESSAGE_MAX_LENGTH + "  "), config) is None
    )  # spaces do not count
    too_long = await length_guard(make_message(content="x" * (MESSAGE_MAX_LENGTH + 1)), config)

    expected = {"length": MESSAGE_MAX_LENGTH + 1, "limit": MESSAGE_MAX_LENGTH}
    assert too_long == Verdict("too_long", expected, keep_message=True)  # (kept: the user can copy and shorten it)


async def test_the_length_is_the_one_the_message_has_when_it_is_shown() -> None:
    mentions = make_message(content="<@123456789012345678>" * 60)  # 1260 characters as they were typed ...
    mentions.clean_content = "@Bob" * 60  # ... and 240 once the names are in

    assert await length_guard(mentions, connect(make_runtime())) is None


# noinspection PyUnresolvedReferences
async def test_the_message_listener_hands_messages_to_the_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = make_runtime()
    runtime.started = True
    runtime.pipeline = MagicMock(handle=AsyncMock())
    monkeypatch.setattr(messages_module, "get_runtime", lambda: runtime)
    message = make_message()

    await GlobalChatMessages(MagicMock()).on_message(message)

    runtime.pipeline.handle.assert_awaited_once_with(message)


# noinspection PyUnresolvedReferences
async def test_messages_before_the_chat_is_running_are_not_looked_at(monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = make_runtime()
    runtime.started = False
    runtime.pipeline = MagicMock(handle=AsyncMock())
    monkeypatch.setattr(messages_module, "get_runtime", lambda: runtime)

    await GlobalChatMessages(MagicMock()).on_message(make_message())

    runtime.pipeline.handle.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_an_error_with_one_message_is_logged_and_does_not_leave_the_listener(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = make_runtime()
    runtime.started = True
    runtime.pipeline = MagicMock(handle=AsyncMock(side_effect=RuntimeError("a bug")))
    monkeypatch.setattr(messages_module, "get_runtime", lambda: runtime)

    with caplog.at_level(logging.ERROR, logger="discord"):
        await GlobalChatMessages(MagicMock()).on_message(make_message(message_id=42))

    assert "could not handle message 42" in caplog.text


async def test_the_message_cog_is_registered() -> None:
    client = MagicMock()
    client.add_cog = AsyncMock()

    await messages_module.setup(client)

    assert isinstance(last_await(client.add_cog).args[0], GlobalChatMessages)

import asyncio
import logging
import random
import re
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Forbidden, HTTPException, TextChannel, VoiceChannel

from core.enums.global_chat import GuildStatus
from core.enums.language import SupportedLanguage
from features.global_chat.channel import topic as topic_module
from features.global_chat.channel.topic import (
    ChatNumbers,
    TopicService,
    adapt,
    default_template,
    is_default,
    pattern,
    render,
)
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import MAX_TOPIC_LENGTH
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
NUMBERS = ChatNumbers(servers=12, users=3456)


#
#                                       THE TEXT
#


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
def test_the_description_of_the_bot_fits_into_a_channel_and_has_both_counters(language: SupportedLanguage) -> None:
    template = default_template(language)
    text = render(template, NUMBERS, language)

    assert len(text) <= MAX_TOPIC_LENGTH
    assert len(re.findall(r"(?<!\{)\{user}(?!})", template)) == 1  # (the hint writes them twice: `{{user}}`)
    assert len(re.findall(r"(?<!\{)\{server}(?!})", template)) == 1
    assert "global_chat." not in text


def test_the_german_description_is_the_text_with_the_counters_filled_in_and_the_variables_named_at_the_end() -> None:
    text = render(default_template(GERMAN), NUMBERS, GERMAN)

    assert text.startswith("**<a:cursor:998980935896793148> - KLICK MICH FÜR MEHR INFOS**\n\n𑁉 Hier kannst du ")
    assert "Der Global-Chat erreicht **3.456** User in **12** aktivierten Global-Chats." in text
    assert text.endswith(
        "indem du die Variablen **{user}** oder **{server}** in die Beschreibung stehen lässt."
    )  # not filled in


def test_the_english_description_writes_its_numbers_the_english_way() -> None:
    text = render(default_template(ENGLISH), ChatNumbers(1234, 1234567), ENGLISH)

    assert "The Global-Chat reaches **1,234,567** users in **1,234** enabled Global-Chats." in text
    assert text.endswith("by leaving the variables **{user}** or **{server}** in the description.")


def test_a_counter_written_twice_stays_the_text_and_every_counter_is_filled_in_wherever_it_stands() -> None:
    text = render("{user} - {server} - {{user}} - {{server}} - {user}", ChatNumbers(5, 70), GERMAN)

    assert text == "70 - 5 - {user} - {server} - 70"


def test_what_a_template_makes_is_known_again_whatever_the_numbers_are() -> None:
    template = "We reach {user} people on {server} servers. {{user}}!"
    made = pattern(template)

    assert made.fullmatch(render(template, ChatNumbers(1, 2), ENGLISH))
    assert made.fullmatch(render(template, ChatNumbers(1234, 56789), GERMAN))
    assert made.fullmatch(render(template, ChatNumbers(1234, 56789), ENGLISH))
    assert not made.fullmatch("We reach many people on {server} servers. {user}!")  # the counter is not a number
    assert not made.fullmatch("We reach 1 people on 2 servers. {user}")  # something else


def test_the_description_of_the_bot_is_known_in_every_language() -> None:
    assert is_default(render(default_template(GERMAN), NUMBERS, GERMAN))
    assert is_default(render(default_template(ENGLISH), NUMBERS, ENGLISH))
    assert not is_default("Our own channel")
    assert not is_default("")


FIRST_DESIGN = {
    GERMAN: "🌍 Global-Chat · alles, was hier geschrieben wird, geht an 12 verbundene Server · Heute: 345 Nachrichten · "
    "Gesamt: 67890 Nachrichten · Status: {state} · Regeln: /global-chat regeln",
    ENGLISH: "🌍 Global-Chat · everything written here is sent to 12 connected servers · Today: 345 messages · "
    "Total: 67890 messages · Status: {state} · Rules: /global-chat rules",
}
FIRST_DESIGN_STATES = {
    GERMAN: ("geöffnet", "für diesen Server geschlossen", "vom Team gesperrt"),
    ENGLISH: ("open", "closed for this server", "locked by the team"),
}


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
def test_the_descriptions_of_earlier_versions_are_the_description_of_the_bot_too(language: SupportedLanguage) -> None:
    for state in FIRST_DESIGN_STATES[language]:
        assert is_default(FIRST_DESIGN[language].format(state=state))

    assert not is_default(FIRST_DESIGN[language].format(state="broken"))  # (not one of its states: somebody wrote that)
    assert not is_default(FIRST_DESIGN[language].format(state=FIRST_DESIGN_STATES[language][0]) + "!")


def test_the_german_description_from_before_user_stood_behind_the_first_counter_is_the_bots_too() -> None:
    earlier = render(default_template(GERMAN), NUMBERS, GERMAN).replace("**3.456** User in", "**3.456** in")

    assert "**3.456** in **12**" in earlier
    assert is_default(earlier)


#
#                                       SMALL CHANGES KEEP THE COUNTERS
#


def _shown(language: SupportedLanguage = GERMAN) -> str:
    """The description of the bot as a server sees it in the channel (with numbers instead of counters)."""
    return render(default_template(language), ChatNumbers(1234, 56789), language)


def _counter_line(template: str) -> str:
    return next(line for line in template.splitlines() if "erreicht" in line)


def test_a_word_changed_somewhere_keeps_the_counters_and_the_explanation_of_them() -> None:
    changed = adapt(default_template(GERMAN), _shown().replace("Hier kannst du", "Hier könnt ihr"))

    assert "Hier könnt ihr **serverweit" in changed
    assert "Der Global-Chat erreicht **{user}** User in **{server}** aktivierten Global-Chats." in changed
    assert changed.endswith("die Variablen **{{user}}** oder **{{server}}** in die Beschreibung stehen lässt.")


def test_a_line_added_above_keeps_everything_else() -> None:
    changed = adapt(default_template(GERMAN), "Willkommen bei uns!\n\n" + _shown())

    assert changed == "Willkommen bei uns!\n\n" + default_template(GERMAN)


def test_the_explanation_of_the_counters_can_be_removed_without_losing_them() -> None:
    changed = adapt(default_template(GERMAN), _shown().split("\n\n<:arrow1:")[0])

    assert "**{user}** User in **{server}**" in changed
    assert "{{" not in changed


def test_a_number_the_server_wrote_itself_stays_a_number_and_does_not_confuse_the_counters() -> None:
    changed = adapt(
        default_template(GERMAN), _shown().replace("Der Global-Chat erreicht", "Seit 2019 erreicht der Global-Chat")
    )

    assert "Seit 2019 erreicht der Global-Chat **{user}** User in **{server}**" in changed


def test_a_counter_whose_number_the_server_replaced_is_gone_but_the_other_one_stays() -> None:
    changed = adapt(default_template(GERMAN), _shown().replace("**56.789**", "**viele**"))

    assert "erreicht **viele** User in **{server}** aktivierten" in changed


def test_numbers_without_the_words_around_them_are_no_counters() -> None:
    changed = adapt(default_template(GERMAN), "Unser Chat seit 2019 mit **100** Leuten, **5** davon neu.")

    assert changed == "Unser Chat seit 2019 mit **100** Leuten, **5** davon neu."


def test_a_variable_the_server_typed_is_a_counter() -> None:
    assert adapt("Only text", "Hi {user}, welcome to {server} servers") == "Hi {user}, welcome to {server} servers"


def test_a_description_changed_again_keeps_its_counters_too() -> None:
    first = adapt(default_template(GERMAN), _shown().replace("Hier kannst du", "Hier könnt ihr"))
    seen = render(first, ChatNumbers(9, 99), GERMAN)  # what the channel says after the bot wrote it

    second = adapt(first, seen.replace("Rechtsklicke", "Klicke rechts"))

    assert second == first.replace("Rechtsklicke", "Klicke rechts")


def test_the_counters_are_found_again_in_english_too() -> None:
    changed = adapt(default_template(ENGLISH), _shown(ENGLISH).replace("Here you can chat", "Here everybody can chat"))

    assert "reaches **{user}** users in **{server}** enabled" in changed
    assert "**{{user}}** or **{{server}}**" in changed


#
#                                       THE SERVICE
#


class Topics:
    """One English server (guild 1, 100 members, 4 of them bots) with a text channel that has `topic`."""

    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch, topic: str | None = None) -> None:
        self.runtime = make_runtime()
        connect(self.runtime, 1, 10, language=ENGLISH)
        self.channel = MagicMock(spec=TextChannel)
        self.channel.topic = topic
        self.channel.edit = AsyncMock()
        self.client = MagicMock()
        self.client.get_channel.return_value = self.channel
        self.members: dict[int, ServerStats] = {1: ServerStats(1, "One", None, 100, 4, None)}
        self.stats = MagicMock()
        self.stats.get.side_effect = self.members.get
        self.stored = AsyncMock()
        monkeypatch.setattr(topic_module, "set_guild_topic_template", self.stored)
        self.service = TopicService(self.client, self.runtime.registry, self.stats)

    @property
    def config(self) -> Any:
        return self.runtime.registry.get(1)

    @property
    def numbers(self) -> ChatNumbers:
        return ChatNumbers(servers=1, users=96)

    @property
    def written(self) -> str:
        return last_await(self.channel.edit).kwargs["topic"]


@pytest.fixture
def topics(monkeypatch: pytest.MonkeyPatch) -> Topics:
    return Topics(monkeypatch)


def test_the_numbers_are_counted_once_for_the_whole_chat_without_bots(topics: Topics) -> None:
    connect(topics.runtime, 2, 20)
    connect(topics.runtime, 3, 30, status=GuildStatus.CLOSED)
    connect(topics.runtime, 4, 40)
    connect(topics.runtime, 5, 50)
    topics.members[2] = ServerStats(2, "Two", None, 1000, None, None)  # its bots are not known yet: everybody counts
    topics.members[3] = ServerStats(3, "Three", None, 5000, 0, None)  # closed: not reached
    topics.members[5] = ServerStats(5, "Five", None, 2, 9, None)  # (never below zero)
    # server 4 has not been counted yet

    assert topics.service.numbers() == ChatNumbers(servers=4, users=96 + 1000 + 0)


@pytest.mark.parametrize("empty", [None, "", "  \n "])
async def test_a_channel_without_a_description_gets_the_one_of_the_bot_in_the_language_of_the_server(
    monkeypatch: pytest.MonkeyPatch, empty: str | None
) -> None:
    for language in (GERMAN, ENGLISH):
        topics = Topics(monkeypatch, topic=empty)
        topics.runtime.registry.set_language(1, language)

        assert await topics.service.refresh(topics.config, new_channel=True) is True

        assert topics.written == render(default_template(language), topics.numbers, language)
        topics.stored.assert_not_awaited()  # (it never had a description of its own)


async def test_a_channel_that_has_a_description_keeps_it_when_the_chat_is_set_up_there(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic="Our own channel")

    assert await topics.service.refresh(topics.config, new_channel=True) is False

    topics.channel.edit.assert_not_awaited()  # nothing is written over it
    topics.stored.assert_awaited_once_with(1, "Our own channel")  # (and it is the description of the server from now on)
    assert topics.config.topic_template == "Our own channel"


async def test_the_counters_a_description_has_were_written_by_the_server_and_are_filled_in_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic="We are {user} people")

    assert await topics.service.refresh(topics.config, new_channel=True) is True

    assert topics.written == "We are 96 people"
    topics.stored.assert_awaited_once_with(1, "We are {user} people")


async def test_the_description_of_the_bot_that_a_channel_has_is_the_description_of_the_bot_still(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic=render(default_template(GERMAN), ChatNumbers(7, 7), GERMAN))  # (the server came back)

    assert await topics.service.refresh(topics.config, new_channel=True) is True

    assert topics.written == render(default_template(ENGLISH), topics.numbers, ENGLISH)  # its language, new numbers
    topics.stored.assert_not_awaited()


async def test_a_chat_that_moved_to_a_channel_with_a_description_keeps_that_one_and_forgets_the_old_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic="The text of the new channel")
    topics.runtime.registry.set_topic_template(1, "The text of the old channel: {user}")

    assert await topics.service.refresh(topics.config, new_channel=True) is False

    topics.channel.edit.assert_not_awaited()
    topics.stored.assert_awaited_once_with(1, "The text of the new channel")


async def test_a_description_that_is_the_one_of_the_server_already_is_not_stored_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic="Our own channel")
    topics.runtime.registry.set_topic_template(1, "Our own channel")

    assert await topics.service.refresh(topics.config, new_channel=True) is False

    topics.stored.assert_not_awaited()
    topics.channel.edit.assert_not_awaited()


async def test_a_chat_that_moved_to_an_empty_channel_gets_the_description_of_the_bot_and_forgets_the_old_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topics = Topics(monkeypatch, topic=None)
    topics.runtime.registry.set_topic_template(1, "Our own channel")

    assert await topics.service.refresh(topics.config, new_channel=True) is True

    assert is_default(topics.written)
    topics.stored.assert_awaited_once_with(1, None)  # remembered in the database ...
    assert topics.config.topic_template is None  # ... and in memory


@pytest.mark.parametrize("language", [GERMAN, ENGLISH])
async def test_a_description_of_an_earlier_version_is_written_anew_and_not_taken_for_the_servers_own(
    topics: Topics, language: SupportedLanguage
) -> None:
    topics.runtime.registry.set_language(1, language)
    topics.channel.topic = FIRST_DESIGN[language].format(state=FIRST_DESIGN_STATES[language][0])

    assert await topics.service.refresh(topics.config) is True

    assert topics.written == render(default_template(language), topics.numbers, language)
    topics.stored.assert_not_awaited()  # (it was never the description of the server)


async def test_the_numbers_of_the_description_of_the_bot_are_written_again_when_they_changed(topics: Topics) -> None:
    topics.channel.topic = render(default_template(ENGLISH), ChatNumbers(7, 99999), ENGLISH)

    assert await topics.service.refresh(topics.config) is True

    assert topics.written == render(default_template(ENGLISH), topics.numbers, ENGLISH)
    topics.stored.assert_not_awaited()  # it is still the description of the bot


async def test_a_description_whose_numbers_did_not_change_is_not_written_again(topics: Topics) -> None:
    text = render(default_template(ENGLISH), topics.numbers, ENGLISH)
    topics.channel.topic = f"\n{text}  \r\n"  # (Discord does not keep the spaces and lines around it)

    assert await topics.service.refresh(topics.config) is False

    topics.channel.edit.assert_not_awaited()


async def test_a_server_that_changed_its_language_gets_the_description_of_the_bot_in_the_new_one(topics: Topics) -> None:
    topics.channel.topic = render(default_template(GERMAN), topics.numbers, GERMAN)

    assert await topics.service.refresh(topics.config) is True

    assert topics.written == render(default_template(ENGLISH), topics.numbers, ENGLISH)
    topics.stored.assert_not_awaited()


async def test_a_description_with_counters_that_a_server_wrote_keeps_them_up_to_date(topics: Topics) -> None:
    topics.channel.topic = "Welcome! We reach {user} people on {server} servers."

    assert await topics.service.refresh(topics.config) is True  # the server wrote it: its own description from now on

    assert topics.written == "Welcome! We reach 96 people on 1 servers."
    topics.stored.assert_awaited_once_with(1, "Welcome! We reach {user} people on {server} servers.")
    assert topics.config.topic_template == "Welcome! We reach {user} people on {server} servers."

    # later rounds: the channel says what the template made, so only the numbers change
    topics.stored.reset_mock()
    topics.channel.topic = topics.written
    topics.members[1] = ServerStats(1, "One", None, 200, 4, None)

    assert await topics.service.refresh(topics.config) is True

    assert topics.written == "Welcome! We reach 196 people on 1 servers."
    topics.stored.assert_not_awaited()


async def test_a_small_change_of_the_description_of_the_bot_keeps_its_counters_and_they_keep_counting(
    topics: Topics,
) -> None:
    shown = render(default_template(ENGLISH), ChatNumbers(7, 7), ENGLISH)
    topics.channel.topic = shown.replace("Here you can chat", "Here everybody can chat")

    assert await topics.service.refresh(topics.config) is True

    template = topics.config.topic_template
    assert "Here everybody can chat" in template
    assert "reaches **{user}** users in **{server}**" in template
    topics.stored.assert_awaited_once_with(1, template)
    assert "reaches **96** users in **1** enabled" in topics.written  # (the counters count again)
    assert topics.written.endswith("by leaving the variables **{user}** or **{server}** in the description.")

    # the server changes it once more: it does not have to name the counters again
    topics.stored.reset_mock()
    topics.channel.topic = topics.written.replace("Right-click", "Click")
    topics.members[1] = ServerStats(1, "One", None, 300, 4, None)

    assert await topics.service.refresh(topics.config) is True

    assert "reaches **296** users in **1** enabled" in topics.written
    assert "Click (or long-press" in topics.written
    topics.stored.assert_awaited_once()


async def test_a_description_without_counters_is_left_alone_and_never_written_over(topics: Topics) -> None:
    topics.channel.topic = "Just a chat for everybody."

    assert await topics.service.refresh(topics.config) is False

    topics.stored.assert_awaited_once_with(1, "Just a chat for everybody.")
    topics.channel.edit.assert_not_awaited()

    topics.stored.reset_mock()
    assert await topics.service.refresh(topics.config) is False  # (and next time it is known)
    topics.stored.assert_not_awaited()
    topics.channel.edit.assert_not_awaited()


async def test_a_server_that_empties_the_description_gets_none(topics: Topics) -> None:
    topics.channel.topic = None

    assert await topics.service.refresh(topics.config) is False

    topics.stored.assert_awaited_once_with(1, "")
    assert topics.config.topic_template == ""
    topics.channel.edit.assert_not_awaited()


async def test_a_server_that_writes_a_new_description_over_its_own_gets_the_new_one(topics: Topics) -> None:
    topics.runtime.registry.set_topic_template(1, "Old: {user}")
    topics.channel.topic = "New: {server} servers"

    assert await topics.service.refresh(topics.config) is True

    assert topics.written == "New: 1 servers"
    topics.stored.assert_awaited_once_with(1, "New: {server} servers")


async def test_a_description_that_would_be_too_long_with_its_numbers_is_not_written(topics: Topics) -> None:
    topics.channel.topic = "{user}" * 170  # 1020 characters: it fits, but not with big numbers
    topics.members[1] = ServerStats(1, "One", None, 1_234_567, 0, None)

    assert await topics.service.refresh(topics.config) is False

    topics.channel.edit.assert_not_awaited()
    topics.stored.assert_awaited_once()  # (it is still the description of the server)


@pytest.mark.parametrize("kind", ["voice", "missing", "broken"])
async def test_only_working_text_channels_get_a_description(topics: Topics, kind: str) -> None:
    if kind == "voice":
        topics.client.get_channel.return_value = MagicMock(spec=VoiceChannel)
    elif kind == "missing":
        topics.client.get_channel.return_value = None
    else:
        topics.runtime.registry.set_status(1, GuildStatus.BROKEN)

    assert await topics.service.refresh(topics.config, new_channel=True) is False

    topics.channel.edit.assert_not_awaited()


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_a_description_that_cannot_be_written_is_no_error(
    topics: Topics, error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    topics.channel.edit.side_effect = error(SimpleNamespace(status=403, reason="x"), "no")

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await topics.service.refresh(topics.config, new_channel=True) is False

    assert "Could not write the description" in caplog.text


# noinspection PyUnresolvedReferences
async def test_all_descriptions_are_written_one_after_the_other_with_pauses(
    topics: Topics, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(topics.runtime, 2, 20, language=GERMAN)
    topics.members[2] = ServerStats(2, "Two", None, 50, 0, None)
    topics.channel.topic = render(default_template(ENGLISH), ChatNumbers(7, 7), ENGLISH)
    pauses = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pauses)
    counted = MagicMock(wraps=topics.service.numbers)
    monkeypatch.setattr(topics.service, "numbers", counted)

    written = await topics.service.refresh_all(spread_seconds=20, jitter=random.Random(1))

    assert written == 2  # (both servers use the same channel here)
    assert pauses.await_count == 2
    assert all(5 <= call.args[0] <= 15 for call in pauses.await_args_list)
    counted.assert_called_once()  # counted once for all servers


# noinspection PyUnresolvedReferences
async def test_a_server_whose_description_fails_does_not_stop_the_round(
    topics: Topics, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    connect(topics.runtime, 2, 20)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    refreshed: list[int] = []

    async def refresh(config: Any, *_: Any, **__: Any) -> bool:
        if config.guild_id == 1:
            raise RuntimeError("a bug")
        refreshed.append(config.guild_id)
        return True

    monkeypatch.setattr(topics.service, "refresh", refresh)

    with caplog.at_level(logging.ERROR, logger="discord"):
        assert await topics.service.refresh_all(spread_seconds=0) == 1

    assert refreshed == [2]
    assert "Could not refresh the Global-Chat description of server 1" in caplog.text


async def test_a_round_without_servers_does_nothing() -> None:
    service = TopicService(MagicMock(), make_runtime().registry, MagicMock())

    assert await service.refresh_all() == 0


# noinspection PyUnresolvedReferences
async def test_a_round_uses_its_own_random_numbers_by_default(topics: Topics, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    topics.channel.topic = render(default_template(ENGLISH), ChatNumbers(7, 7), ENGLISH)

    assert await topics.service.refresh_all(spread_seconds=0) == 1


# noinspection PyUnresolvedReferences
async def test_a_round_works_with_the_server_as_it_is_now_not_as_it_was_when_the_round_began(
    topics: Topics, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    topics.channel.topic = "Hi {user}"
    configs: list[Any] = []

    async def refresh(config: Any, *_: Any, **__: Any) -> bool:
        configs.append(config)
        return False

    monkeypatch.setattr(topics.service, "refresh", refresh)
    before = topics.config
    topics.runtime.registry.set_topic_template(1, "Hi {user}")  # changes while the round runs: the new one is used
    monkeypatch.setattr(topics.runtime.registry, "all", lambda: (before,))

    await topics.service.refresh_all(spread_seconds=0)

    assert configs[0].topic_template == "Hi {user}"

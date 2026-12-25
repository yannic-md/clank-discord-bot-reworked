import logging
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, Forbidden, HTTPException, SeparatorSpacing
from discord.ui import ActionRow, Button, MediaGallery, Section, Separator, TextDisplay, Thumbnail

from core.db.models.global_chat.counter import GlobalChatCounter
from core.db.repositories.global_chat import counter_repository, message_repository
from core.db.repositories.global_chat.departure_repository import Departure
from core.enums.global_chat import GuildStatus, MessageStatus, MessageType, QueuePriority
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat import config as config_module
from features.global_chat.channel import welcome as welcome_module
from features.global_chat.channel.welcome import WelcomeService, intro_view, welcome_message
from features.global_chat.common.permissions import bot_invite_url
from features.global_chat.common.sanitize import ZERO_WIDTH_SPACE
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import BANNER_URL, INTRO_ACCENT_COLOUR, WELCOME_ACCENT_COLOUR, WELCOME_AWAY_HOURS
from features.global_chat.delivery.jobs import DeliveryAction
from features.global_chat.entrypoints.commands.after_setup import after_setup
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.message_flow import store as store_module
from features.global_chat.message_flow.store import MessageStore
from features.global_chat.setup import setup_service
from features.global_chat.setup.setup_service import SetupOutcome, SetupResult
from tests.db_support import FakeSession, compiled, sql, use_session
from tests.global_chat.command_support import patch_commands
from tests.global_chat.queue_support import ScriptedSender, last_await, make_queue, pinged, settle
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
SUPPORT_URL = "https://discord.gg/support-example"


# noinspection PyUnresolvedReferences
@pytest.fixture(autouse=True)
def support_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """The invite of the support server comes from the `.env`: the tests bring their own."""
    monkeypatch.setattr(welcome_module, "SUPPORT_SERVER_URL", SUPPORT_URL)


#
#                                       COUNTERS
#


async def test_a_counter_is_counted_up_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, counter_repository, FakeSession())

    await counter_repository.add_to_counter("messages_total", 5)

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_counter")
    assert "ON DUPLICATE KEY UPDATE value = (global_chat_counter.value + VALUES(value))" in statement
    assert compiled(session.statements[0]).params["value"] == 5
    assert session.commits == 1


@pytest.mark.parametrize(("row", "expected"), [(GlobalChatCounter(name="x", value=42), 42), (None, 0)])
async def test_a_counter_that_was_never_counted_is_zero(monkeypatch: pytest.MonkeyPatch, row: Any, expected: int) -> None:
    use_session(monkeypatch, counter_repository, FakeSession(get_result=row))

    assert await counter_repository.get_counter("x") == expected


@pytest.mark.parametrize(("counted", "expected"), [(7, 7), (None, 0)])
async def test_the_messages_since_a_time_are_counted_without_the_deleted(
    monkeypatch: pytest.MonkeyPatch, counted: int | None, expected: int
) -> None:
    session = use_session(monkeypatch, message_repository, FakeSession(scalar_result=counted))

    assert await message_repository.count_messages_since(datetime(2026, 12, 7)) == expected

    text = sql(session.statements[0])
    assert "count(*)" in text.lower()
    assert "global_chat_message.status != " in text


# noinspection PyUnresolvedReferences
async def test_every_message_that_was_passed_on_is_counted_when_the_store_writes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    counted = AsyncMock()
    monkeypatch.setattr(store_module, "add_to_counter", counted)
    monkeypatch.setattr(store_module, "store_messages", AsyncMock())
    monkeypatch.setattr(store_module, "store_deliveries", AsyncMock())
    monkeypatch.setattr(store_module, "set_messages_status", AsyncMock())
    store = MessageStore()
    store.mark_distributed(1)
    store.mark_distributed(2)

    await store.flush()

    counted.assert_awaited_once_with("messages_total", 2)


#
#                                       WELCOME
#


def _stats(
    *, icon: str | None = "https://cdn/i.png", description: str | None = "We are cool", bots: int | None = 3
) -> ServerStats:
    return ServerStats(2, "New *Server*", icon, 1500, bots, description)


def _buttons(message: Any) -> list[Button]:
    return [child for child in message.view.walk_children() if isinstance(child, Button)]


def _texts(view: Any) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


def test_the_invite_of_the_bot_asks_for_what_the_chat_needs() -> None:
    url = bot_invite_url(12345)

    assert "client_id=12345" in url
    assert "scope=bot+applications.commands" in url
    assert "permissions=" in url


def test_every_server_is_told_about_the_newcomer_with_its_size_its_description_and_a_button_to_join() -> None:
    message = welcome_message(ENGLISH, _stats(), "New *Server*", "https://discord.gg/abc")

    (container,) = message.view.children  # type: ignore[union-attr]
    assert container.accent_colour == Colour(WELCOME_ACCENT_COLOUR)  # type: ignore[union-attr]
    (section,) = (child for child in message.view.walk_children() if isinstance(child, Section))  # type: ignore[union-attr]
    picture = section.accessory
    assert isinstance(picture, Thumbnail)
    assert picture.media.url == "https://cdn/i.png"
    assert _texts(section) == [
        "## `💚` A warm welcome!\n"
        "_A new Discord server has joined this Global-Chat!_\n"
        "_Welcome to the **most active Global-Chat in Germany**!_\n"
        "\n"
        "┏`📚` › **Server name:** `New *Server*`\n"
        "┗`👥` › **Members:** `1,497👤`\n"  # the 3 bots are not counted
        "\n"
        "> We are cool\n"
        "\u2800"  # a line that shows nothing: the room above the line below (a separator has as much below as above)
    ]
    assert [(button.label, str(button.emoji), button.url) for button in _buttons(message)] == [
        ("Join server", "📍", "https://discord.gg/abc")  # (no button to invite the bot)
    ]
    order = [type(child).__name__ for child in container.children]  # type: ignore[union-attr]
    assert order == ["Section", "Separator", "ActionRow"]
    separator = container.children[1]  # type: ignore[union-attr]
    assert separator.visible and separator.spacing is SeparatorSpacing.small  # (the room below it stays small)


def test_the_german_announcement_counts_with_a_dot() -> None:
    message = welcome_message(GERMAN, _stats(), "Neu", None)

    text = _texts(message.view)[0]
    assert text.startswith("## `💚`-lich Willkommen!\n_Ein neuer Discord-Server hat diesen Global-Chat betreten!_\n")
    assert "┗`👥` › **Mitglieder:** `1.497👤`" in text


def test_the_members_of_a_newcomer_are_all_of_them_while_its_bots_are_not_counted_yet() -> None:
    message = welcome_message(ENGLISH, _stats(bots=None), "Server", None)

    assert "`1,500👤`" in _texts(message.view)[0]


def test_a_newcomer_without_invite_picture_or_statistics_is_still_announced() -> None:
    message = welcome_message(GERMAN, None, "Server", None)

    assert _buttons(message) == []
    assert not [child for child in message.view.walk_children() if isinstance(child, (Separator, ActionRow))]  # type: ignore[union-attr]
    sections = [child for child in message.view.walk_children() if isinstance(child, Section)]  # type: ignore[union-attr]
    assert sections == []
    text = _texts(message.view)[0]
    assert text.endswith("\n\n┗`📚` › **Server-Name:** `Server`")  # nothing follows: no members, no description, no line

    plain = welcome_message(ENGLISH, _stats(icon=None, description=None), "Server", None)
    assert [child for child in plain.view.walk_children() if isinstance(child, Section)] == []  # type: ignore[union-attr]
    assert _texts(plain.view)[0].endswith("`1,497👤`")


def test_the_name_of_a_newcomer_cannot_end_the_code_it_is_shown_in() -> None:
    message = welcome_message(ENGLISH, None, "Evil` @everyone", None)

    assert "**Server name:** `Evil' @everyone`" in _texts(message.view)[0]


def test_the_description_of_a_newcomer_cannot_ping_anybody_on_the_servers_that_read_it() -> None:
    message = welcome_message(ENGLISH, _stats(description="Hi @everyone, @here and @HERE <@&5> <@6> <#7>"), "Server", None)

    quote = _texts(message.view)[0].split("\n\n")[-1]
    no_ping = f"@{ZERO_WIDTH_SPACE}"
    assert quote == f"> Hi {no_ping}everyone, {no_ping}here and {no_ping}HERE @role @user #channel"


def test_a_long_description_is_cut_and_stays_one_quoted_line() -> None:
    words = "word " * 200
    message = welcome_message(ENGLISH, _stats(description=f"first line\n\n{words}"), "Server", None)

    quote = _texts(message.view)[0].split("\n\n")[-1]
    assert quote.startswith("> first line word word")
    assert "\n" not in quote
    assert quote.endswith("…")
    assert len(quote) <= welcome_module.DESCRIPTION_LIMIT + len("> ")


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_the_introduction_of_a_new_server_has_every_text_and_two_buttons(language: SupportedLanguage) -> None:
    view = intro_view(language, "https://bot.invite")

    (container,) = view.children
    assert container.accent_colour == Colour(INTRO_ACCENT_COLOUR)  # type: ignore[attr-defined]
    texts = _texts(view)
    assert texts == [
        translate(language, "global_chat.welcome.intro.title"),
        translate(language, "global_chat.welcome.intro.text"),
    ]
    assert all("global_chat." not in text for text in texts)
    separators = [child for child in view.walk_children() if isinstance(child, Separator)]
    assert [separator.spacing for separator in separators] == [SeparatorSpacing.large]
    assert [(button.label, str(button.emoji), button.url) for button in _buttons(SimpleNamespace(view=view))] == [
        (translate(language, "global_chat.welcome.invite_bot"), "🤖", "https://bot.invite"),
        (translate(language, "global_chat.welcome.support"), "🚑", SUPPORT_URL),
    ]


def test_the_introduction_is_the_design_of_the_template() -> None:
    german = _texts(intro_view(GERMAN, "https://bot.invite"))

    assert german[0] == "## <a:love:855117868256198767>-lich Willkommen in Clank's Global-Chat!"
    assert german[1].startswith("<:arrow2:893217987396513853> Der Global-Chat wurde erfolgreich **aktiviert**")
    assert "### `🚔` ~ WIE WIRD DER CHAT MODERIERT?\n<:arrow1:893218080090640455>Ein externes," in german[1]
    assert german[1].endswith("wenn du die Nachricht rechtsklickst.")


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_the_introduction_shows_the_banner_above_the_buttons(language: SupportedLanguage) -> None:
    view = intro_view(language, "https://bot.invite")

    (gallery,) = (child for child in view.walk_children() if isinstance(child, MediaGallery))
    assert [(item.media.url, item.description) for item in gallery.items] == [
        ("https://i.imgur.com/JkT98BM.png", "Global-Chat Banner")
    ]
    assert BANNER_URL == "https://i.imgur.com/JkT98BM.png"
    order = [type(child).__name__ for child in view.walk_children()]
    assert (
        order.index("Separator") < order.index("MediaGallery") < order.index("ActionRow")
    )  # the buttons stay at the bottom


def test_the_introduction_has_no_picture_when_no_banner_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_module, "BANNER_URL", None)

    view = intro_view(GERMAN, "https://bot.invite")

    assert not [child for child in view.walk_children() if isinstance(child, MediaGallery)]
    assert len(_buttons(SimpleNamespace(view=view))) == 2


# noinspection PyUnresolvedReferences
def test_the_introduction_has_no_support_button_when_no_support_server_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(welcome_module, "SUPPORT_SERVER_URL", "")

    (invite,) = _buttons(SimpleNamespace(view=intro_view(GERMAN, "https://bot.invite")))

    assert invite.url == "https://bot.invite"


class Welcoming:
    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime = make_runtime()
        self.runtime.client.user = SimpleNamespace(id=999, name="Clank")
        self.new = connect(self.runtime, 1, 10, language=ENGLISH)
        connect(self.runtime, 2, 20, language=GERMAN)
        connect(self.runtime, 3, 30, language=ENGLISH, status=GuildStatus.CLOSED)
        self.sender = ScriptedSender()
        self.queue, _ = make_queue(self.sender, workers=4)
        self.queue.start()
        self.store = MessageStore()
        self.stats = MagicMock()
        self.stats.get.return_value = _stats()
        self.departure = AsyncMock(return_value=None)  # (it never left)
        monkeypatch.setattr(welcome_module, "get_departure", self.departure)
        self.service = WelcomeService(self.runtime.client, self.runtime.registry, self.stats, self.store, self.queue)


@pytest.fixture
async def welcoming(monkeypatch: pytest.MonkeyPatch) -> Any:
    welcoming = Welcoming(monkeypatch)
    yield welcoming
    await welcoming.queue.stop()


async def test_a_new_server_is_announced_to_every_active_server_in_their_language(welcoming: Welcoming) -> None:
    assert await welcoming.service.announce(welcoming.new, "New Server") is True
    await settle()

    deliveries = {job.guild_id: job for job in welcoming.sender.delivered}
    assert sorted(deliveries) == [1, 2]  # the server that closed its chat is not told
    assert all(
        job.priority is QueuePriority.SERVER_JOIN and job.action is DeliveryAction.SEND for job in deliveries.values()
    )
    assert [(button.label, button.url) for button in _buttons(deliveries[1].payload)] == [
        ("Join server", "https://discord.gg/abc")
    ]
    assert [button.label for button in _buttons(deliveries[2].payload)] == ["Server beitreten"]  # (only this one)
    (record,) = welcoming.store._messages
    assert (record.type, record.author_id, record.origin_guild_id, record.status) == (
        MessageType.SERVER_JOIN,
        None,
        1,
        MessageStatus.PENDING,
    )
    assert welcoming.store._distributed == [record.id]  # marked as done once every server has it


DAY = timedelta(days=1)


@pytest.mark.parametrize(
    ("departure", "news"),
    [
        (None, True),  # it never left: it is new
        (Departure(NOW - DAY, long_ago=True), True),  # away long, and the others connected after it left
        (Departure(NOW - DAY, long_ago=False), False),  # back too soon, whoever came meanwhile
        (Departure(NOW + DAY, long_ago=True), False),  # away long, but nobody connected since
        (Departure(NOW, long_ago=True), False),  # (the same moment is not "after")
    ],
)
async def test_a_server_that_came_back_is_news_after_a_long_time_and_when_another_server_came_meanwhile(
    welcoming: Welcoming, departure: Departure | None, news: bool
) -> None:
    welcoming.departure.return_value = departure

    assert await welcoming.service.is_news(welcoming.new) is news

    welcoming.departure.assert_awaited_once_with(1, WELCOME_AWAY_HOURS)


async def test_only_another_server_counts_as_a_server_that_connected_since(welcoming: Welcoming) -> None:
    welcoming.runtime.registry.remove(2)
    welcoming.runtime.registry.remove(3)  # only the server itself is left, and it joined after it left
    welcoming.departure.return_value = Departure(NOW - DAY, long_ago=True)

    assert await welcoming.service.is_news(welcoming.new) is False


async def test_a_server_that_is_no_news_is_not_announced(welcoming: Welcoming) -> None:
    welcoming.departure.return_value = Departure(NOW - DAY, long_ago=False)

    assert await welcoming.service.announce(welcoming.new, "New Server") is False

    assert welcoming.store._messages == []
    assert welcoming.sender.delivered == []


async def test_a_server_that_came_back_after_a_long_time_is_announced_again(welcoming: Welcoming) -> None:
    welcoming.departure.return_value = Departure(NOW - DAY, long_ago=True)

    assert await welcoming.service.announce(welcoming.new, "New Server") is True
    await settle()

    assert sorted(job.guild_id for job in welcoming.sender.delivered) == [1, 2]


async def test_the_new_server_reads_an_introduction_in_its_channel_and_it_is_pinned(welcoming: Welcoming) -> None:
    channel = MagicMock()
    message = SimpleNamespace(pin=AsyncMock())
    channel.send = AsyncMock(return_value=message)

    assert await welcoming.service.introduce(channel, GERMAN) is True

    message.pin.assert_awaited_once_with(reason="Global-Chat introduction")

    view = last_await(channel.send).kwargs["view"]
    assert _texts(view)[0] == translate(GERMAN, "global_chat.welcome.intro.title")
    invite, support = _buttons(SimpleNamespace(view=view))
    assert "client_id=999" in str(invite.url)  # the invite of this bot
    assert support.url == SUPPORT_URL
    assert pinged(channel.send) == {"parse": []}


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_an_introduction_that_cannot_be_pinned_is_still_an_introduction(
    welcoming: Welcoming, error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    channel = MagicMock()
    message = SimpleNamespace(pin=AsyncMock(side_effect=error(SimpleNamespace(status=403, reason="x"), "no")))
    channel.send = AsyncMock(return_value=message)  # (e.g. the channel has 50 pinned messages already)

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await welcoming.service.introduce(channel, ENGLISH) is True

    assert "Could not pin the Global-Chat introduction" in caplog.text


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_an_introduction_that_cannot_be_sent_is_no_error(welcoming: Welcoming, error: type[HTTPException]) -> None:
    channel = MagicMock()
    channel.send = AsyncMock(side_effect=error(SimpleNamespace(status=403, reason="x"), "no"))

    assert await welcoming.service.introduce(channel, ENGLISH) is False


#
#                                       AFTER THE SETUP
#


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    runtime.welcome = MagicMock(introduce=AsyncMock(), announce=AsyncMock())
    runtime.topic = MagicMock(refresh=AsyncMock())
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    return runtime


async def test_a_new_server_gets_the_introduction_the_announcement_and_its_description(runtime: Any) -> None:
    config = connect(runtime, 1, 10, language=GERMAN)
    channel = MagicMock()

    await after_setup("My Server", channel, config, first_time=True)

    runtime.welcome.introduce.assert_awaited_once_with(channel, GERMAN)
    runtime.welcome.announce.assert_awaited_once_with(config, "My Server")
    runtime.topic.refresh.assert_awaited_once_with(config, new_channel=True)


async def test_a_server_that_does_not_want_to_be_announced_still_gets_the_introduction_and_its_description(
    runtime: Any,
) -> None:
    config = connect(runtime, 1, 10, language=GERMAN)
    channel = MagicMock()

    await after_setup("My Server", channel, config, first_time=True, announce=False)

    runtime.welcome.introduce.assert_awaited_once_with(channel, GERMAN)
    runtime.welcome.announce.assert_not_awaited()
    runtime.topic.refresh.assert_awaited_once_with(config, new_channel=True)


async def test_a_moved_chat_gets_the_description_of_the_bot_but_a_repaired_one_keeps_its_own(runtime: Any) -> None:
    config = connect(runtime, 1, 10)

    await after_setup("My Server", MagicMock(), config, first_time=False, moved=True)
    runtime.topic.refresh.assert_awaited_once_with(config, new_channel=True)

    runtime.topic.refresh.reset_mock()
    await after_setup("My Server", MagicMock(), config, first_time=False)

    runtime.welcome.introduce.assert_not_awaited()
    runtime.welcome.announce.assert_not_awaited()
    runtime.topic.refresh.assert_awaited_once_with(config, new_channel=False)


async def test_a_failure_after_the_setup_does_not_undo_it(runtime: Any, caplog: pytest.LogCaptureFixture) -> None:
    config = connect(runtime, 1, 10)
    runtime.welcome.introduce.side_effect = RuntimeError("a bug")

    with caplog.at_level(logging.ERROR, logger="discord"):
        await after_setup("My Server", MagicMock(), config, first_time=True)

    assert "could not finish the setup" in caplog.text
    runtime.topic.refresh.assert_not_awaited()


@pytest.fixture
def first_setup(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A first setup of server 1 that works (what `set_up` answers), and the interaction of the admin who ran it."""
    config = connect(runtime, 1, 10, language=ENGLISH)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=ENGLISH))
    monkeypatch.setattr(
        setup_service,
        "set_up",
        AsyncMock(return_value=SetupResult(SetupOutcome.DONE, config=config, first_time=True)),
    )
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.guild.name = "My Server"
    interaction.channel = MagicMock(mention="<#10>")
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return SimpleNamespace(config=config, interaction=interaction)


# noinspection PyUnresolvedReferences
async def test_the_setup_command_follows_a_successful_setup_with_the_welcome(
    runtime: Any, first_setup: SimpleNamespace
) -> None:
    await GlobalChatCommands.setup_chat.callback(GlobalChatCommands(MagicMock()), first_setup.interaction, None)  # type: ignore[arg-type]

    runtime.welcome.announce.assert_awaited_once_with(first_setup.config, "My Server")


# noinspection PyUnresolvedReferences
async def test_the_setup_command_leaves_out_the_announcement_when_the_admin_does_not_want_it(
    runtime: Any, first_setup: SimpleNamespace
) -> None:
    await GlobalChatCommands.setup_chat.callback(GlobalChatCommands(MagicMock()), first_setup.interaction, None, False)  # type: ignore[call-arg, arg-type]

    runtime.welcome.introduce.assert_awaited_once_with(first_setup.interaction.channel, ENGLISH)
    runtime.welcome.announce.assert_not_awaited()
    runtime.topic.refresh.assert_awaited_once_with(first_setup.config, new_channel=True)

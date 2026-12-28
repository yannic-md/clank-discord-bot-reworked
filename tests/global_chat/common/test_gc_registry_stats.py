import asyncio
import random
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import HTTPException, Status

from core.db.repositories.global_chat.guild_repository import GuildRecord
from core.db.repositories.language import guild_language_repository
from core.enums.global_chat import GuildStatus, MessageDesign
from core.enums.language import DEFAULT_LANGUAGE, SupportedLanguage
from features.global_chat.common import registry, stats
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.registry import GuildRegistry
from features.global_chat.common.stats import StatsService
from features.misc.builder.interactive.models import PayloadKind
from tests.db_support import FakeSession, sql, use_session

NOW = datetime(2026, 12, 7, 12, 0, 0)
GERMAN = SupportedLanguage.GERMAN


def _record(guild_id: int = 1, channel_id: int = 10, status: GuildStatus = GuildStatus.ACTIVE) -> GuildRecord:
    return GuildRecord(guild_id, channel_id, 100 + guild_id, "secret-token", "abc", status, None, NOW)


#
#                                       REGISTRY
#


# noinspection PyUnresolvedReferences
async def _loaded(monkeypatch: pytest.MonkeyPatch) -> GuildRegistry:
    records = [_record(1, 10), _record(2, 20, GuildStatus.CLOSED), _record(3, 30, GuildStatus.BROKEN)]
    monkeypatch.setattr(registry, "list_guilds", AsyncMock(return_value=records))
    languages = AsyncMock(return_value={1: GERMAN})
    monkeypatch.setattr(registry, "list_guild_languages", languages)

    guilds = GuildRegistry()
    await guilds.load()
    languages.assert_awaited_once_with([1, 2, 3])
    return guilds


async def test_the_registry_knows_every_server_with_its_language_after_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    assert len(guilds) == 3
    one, two = guilds.get(1), guilds.get(2)
    assert one is not None
    assert two is not None
    assert (one.channel_id, one.language, one.stored_invite_url) == (10, GERMAN, "https://discord.gg/abc")
    assert two.language is DEFAULT_LANGUAGE  # a server without a language setting
    assert guilds.get(99) is None


async def test_a_server_is_found_by_its_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    found = guilds.for_channel(20)

    assert found is not None
    assert found.guild_id == 2
    assert guilds.for_channel(999) is None


async def test_only_active_servers_take_part_and_the_list_follows_every_change(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    assert [config.guild_id for config in guilds.active()] == [1]
    assert guilds.active() is guilds.active()  # not made again for every message

    changed = guilds.set_status(2, GuildStatus.ACTIVE)
    assert changed is not None
    assert changed.is_active
    assert sorted(config.guild_id for config in guilds.active()) == [1, 2]

    assert guilds.set_status(1, GuildStatus.BROKEN) is not None
    assert [config.guild_id for config in guilds.active()] == [2]
    assert guilds.set_status(99, GuildStatus.ACTIVE) is None


async def test_moving_the_chat_replaces_the_channel_and_frees_the_old_one(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    config = guilds.put(_record(1, 11), SupportedLanguage.ENGLISH)

    assert (config.channel_id, config.language) == (11, SupportedLanguage.ENGLISH)
    assert guilds.for_channel(10) is None
    found = guilds.for_channel(11)
    assert found is not None
    assert found.guild_id == 1
    assert len(guilds) == 3


async def test_a_new_server_is_added_and_a_server_that_leaves_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    guilds.put(_record(4, 40), GERMAN)
    assert sorted(config.guild_id for config in guilds.active()) == [1, 4]

    removed = guilds.remove(4)
    assert removed is not None
    assert removed.channel_id == 40
    assert guilds.for_channel(40) is None
    assert [config.guild_id for config in guilds.active()] == [1]
    assert guilds.remove(4) is None


async def test_the_invite_and_the_language_of_a_server_can_change(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    changed = guilds.set_invite(1, None)
    assert changed is not None
    assert changed.stored_invite_url is None
    assert guilds.set_invite(99, "x") is None

    guilds.set_language(1, SupportedLanguage.ENGLISH)
    guilds.set_language(99, GERMAN)  # not connected: ignored
    config = guilds.get(1)
    assert config is not None
    assert config.language is SupportedLanguage.ENGLISH
    assert guilds.get(99) is None


async def test_a_closed_chat_knows_when_it_opens_again_and_why_it_was_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    until = datetime(2026, 12, 9, 12, 0)

    closed = guilds.set_status(1, GuildStatus.CLOSED, closed_until=until, closed_reason="Maintenance")
    assert closed is not None
    assert (closed.status, closed.closed_until, closed.closed_reason) == (GuildStatus.CLOSED, until, "Maintenance")
    assert guilds.get(1) == closed

    with_message = guilds.set_status(1, GuildStatus.CLOSED, closed_until=until, closed_message_id=555)
    assert with_message is not None
    assert with_message.closed_message_id == 555
    assert guilds.set_closed_message(1, 777) is not None
    assert guilds.get(1).closed_message_id == 777  # type: ignore[union-attr]
    assert guilds.set_closed_message(99, 1) is None  # (not connected)

    opened = guilds.set_status(1, GuildStatus.ACTIVE, closed_until=until, closed_reason="Maintenance", closed_message_id=1)
    assert opened is not None
    assert (opened.closed_until, opened.closed_reason, opened.closed_message_id) == (
        None,
        None,
        None,
    )  # only a closed chat has them

    stored = GuildRecord(5, 50, 150, "token", None, GuildStatus.CLOSED, None, NOW, None, None, until, "Why", 333)
    loaded = guilds.put(stored, SupportedLanguage.ENGLISH)
    assert (loaded.closed_until, loaded.closed_reason, loaded.closed_message_id) == (until, "Why", 333)  # as stored


async def test_a_server_can_keep_its_own_description_and_give_it_back(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    assert guilds.active()  # (filled, so the change has to reset it)

    changed = guilds.set_topic_template(1, "Hello {user}")
    assert changed is not None
    assert changed.topic_template == "Hello {user}"
    assert [config.topic_template for config in guilds.active() if config.guild_id == 1] == ["Hello {user}"]
    assert guilds.set_topic_template(99, "x") is None

    again = guilds.set_topic_template(1, None)
    assert again is not None
    assert again.topic_template is None


async def test_the_token_of_a_webhook_does_not_show_up_in_a_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    assert "secret-token" not in repr(guilds.get(1))


async def test_the_languages_of_many_servers_are_read_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(
        monkeypatch,
        guild_language_repository,
        FakeSession(
            rows=[
                SimpleNamespace(guild_id=1, language=GERMAN),
                SimpleNamespace(guild_id=2, language=SupportedLanguage.ENGLISH),
            ]
        ),
    )

    languages = await guild_language_repository.list_guild_languages([1, 2, 3])

    assert languages == {1: GERMAN, 2: SupportedLanguage.ENGLISH}
    assert "languages_guild.guild_id IN" in sql(session.statements[0])


async def test_no_languages_are_read_for_no_servers(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, guild_language_repository, FakeSession())

    assert await guild_language_repository.list_guild_languages([]) == {}
    assert session.statements == []


#
#                                       STATISTICS
#


def _guild(
    guild_id: int = 1,
    *,
    members: list[bool] | None = None,
    chunked: bool = True,
    icon: bool = True,
    member_count: int | None = 5,
) -> SimpleNamespace:
    """A server whose members are bots (`True`) or people (`False`)."""
    return SimpleNamespace(
        id=guild_id,
        name="Cool Server",
        icon=SimpleNamespace(url="https://cdn/icon.png") if icon else None,
        member_count=member_count,
        members=[
            SimpleNamespace(bot=is_bot, status=Status.online if number else Status.offline)
            for number, is_bot in enumerate(members if members is not None else [True, False, False])
        ],
        chunked=chunked,
        description="About us",
        features=[],
    )


def _member(guild: SimpleNamespace, *, bot: bool) -> SimpleNamespace:
    return SimpleNamespace(guild=guild, bot=bot, status=Status.online)


def test_a_server_is_counted_with_its_members_and_its_bots() -> None:
    service = StatsService(MagicMock())
    assert service.get(1) is None
    assert service.tracks(1) is False

    counted = service.refresh(_guild())  # type: ignore[arg-type]

    assert counted == stats.ServerStats(1, "Cool Server", "https://cdn/icon.png", 5, 1, "About us", 2)
    assert service.get(1) == counted
    assert service.tracks(1) is True


def test_a_server_without_an_icon_or_a_member_count_still_has_statistics() -> None:
    counted = StatsService(MagicMock()).refresh(_guild(icon=False, member_count=None))  # type: ignore[arg-type]

    assert counted.icon_url is None
    assert counted.member_count == 3  # the members that are known


def test_the_bot_count_is_left_out_while_the_members_are_not_known_and_kept_as_it_was() -> None:
    service = StatsService(MagicMock())

    assert service.refresh(_guild(chunked=False)).bot_count is None  # type: ignore[arg-type]
    service.refresh(_guild(members=[True, True]))  # type: ignore[arg-type]
    assert service.refresh(_guild(chunked=False)).bot_count == 2  # type: ignore[arg-type]


def test_somebody_joining_or_leaving_changes_the_counts_without_counting_again() -> None:
    service = StatsService(MagicMock())
    guild = _guild(member_count=10)
    service.refresh(guild)  # type: ignore[arg-type]

    guild.member_count = 11
    service.member_joined(_member(guild, bot=True))  # type: ignore[arg-type]
    guild.member_count = 10
    service.member_left(_member(guild, bot=False))  # type: ignore[arg-type]

    counted = service.get(1)
    assert counted is not None
    assert (counted.member_count, counted.bot_count) == (10, 2)


def test_the_counts_never_drop_below_zero_and_work_without_a_guild_member_count() -> None:
    service = StatsService(MagicMock())
    guild = _guild(members=[], member_count=None)
    service.refresh(guild)  # type: ignore[arg-type]

    service.member_left(_member(guild, bot=True))  # type: ignore[arg-type]

    counted = service.get(1)
    assert counted is not None
    assert (counted.member_count, counted.bot_count) == (0, 0)


def test_a_member_whose_bot_count_is_unknown_leaves_it_unknown() -> None:
    service = StatsService(MagicMock())
    guild = _guild(chunked=False)
    service.refresh(guild)  # type: ignore[arg-type]

    service.member_joined(_member(guild, bot=True))  # type: ignore[arg-type]

    counted = service.get(1)
    assert counted is not None
    assert counted.bot_count is None


def test_members_of_a_server_that_is_not_tracked_are_ignored() -> None:
    service = StatsService(MagicMock())

    service.member_joined(_member(_guild(7), bot=True))  # type: ignore[arg-type]

    assert service.get(7) is None


def test_a_server_that_left_is_forgotten() -> None:
    service = StatsService(MagicMock())
    service.refresh(_guild())  # type: ignore[arg-type]

    service.forget(1)
    service.forget(1)

    assert service.get(1) is None


# noinspection PyUnresolvedReferences
async def test_many_servers_are_counted_one_after_the_other_with_pauses_and_the_unknown_ones_are_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    client.get_guild.side_effect = lambda guild_id: _guild(guild_id) if guild_id != 2 else None
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)
    service = StatsService(client)

    await service.refresh_many([1, 2, 3], spread_seconds=30, jitter=random.Random(1))

    assert (service.tracks(1), service.tracks(2), service.tracks(3)) == (True, False, True)
    assert pause.await_count == 3
    assert all(5 <= call.args[0] <= 15 for call in pause.await_args_list)  # about 30 s / 3, with jitter


# noinspection PyUnresolvedReferences
async def test_a_round_without_servers_does_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)

    await StatsService(MagicMock()).refresh_many([])

    pause.assert_not_awaited()


# noinspection PyUnresolvedReferences
async def test_a_round_uses_its_own_random_numbers_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    client.get_guild.return_value = _guild()
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)

    await StatsService(client).refresh_many([1], spread_seconds=0)

    pause.assert_awaited_once_with(0.0)


async def test_a_server_can_choose_its_design_and_has_the_container_until_then(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    assert guilds.get(1).design is MessageDesign.CONTAINER  # type: ignore[union-attr]
    assert guilds.active()  # (filled, so the change has to reset it)

    changed = guilds.set_design(1, MessageDesign.CLASSIC)

    assert changed is not None and changed.design is MessageDesign.CLASSIC
    assert [config.design for config in guilds.active() if config.guild_id == 1] == [MessageDesign.CLASSIC]
    assert guilds.set_design(99, MessageDesign.CLASSIC) is None


async def test_a_server_can_build_a_design_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    template = CustomTemplate.of(PayloadKind.EMBED, "{message}", [])
    assert guilds.active()

    changed = guilds.set_custom_design(1, GERMAN, template)

    assert changed is not None and (changed.design, changed.custom) == (MessageDesign.CUSTOM_EMBED, template)
    assert changed.shown_design is MessageDesign.CUSTOM_EMBED
    assert [config.custom for config in guilds.active() if config.guild_id == 1] == [template]
    # it is kept while another design is used
    other = guilds.set_design(1, MessageDesign.PLAIN)
    assert other is not None and (other.custom, other.shown_design) == (template, MessageDesign.PLAIN)
    assert guilds.set_custom_design(99, GERMAN, template) is None


async def test_every_language_has_a_design_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)
    german = CustomTemplate.of(PayloadKind.EMBED, "{message}", [])
    english = CustomTemplate.of(PayloadKind.CONTAINER, "", [])

    guilds.set_custom_design(1, GERMAN, german)
    both = guilds.set_custom_design(1, SupportedLanguage.ENGLISH, english)

    assert both is not None and both.customs == {GERMAN: german, SupportedLanguage.ENGLISH: english}
    # (the design that is shown follows the language of the server, not the template that was built last)
    assert (both.custom, both.shown_design) == (german, MessageDesign.CUSTOM_EMBED)
    guilds.set_language(1, SupportedLanguage.ENGLISH)
    now = guilds.get(1)
    assert now is not None and (now.custom, now.shown_design) == (english, MessageDesign.CUSTOM_CONTAINER)


async def test_a_language_without_a_design_of_its_own_gets_the_container(monkeypatch: pytest.MonkeyPatch) -> None:
    guilds = await _loaded(monkeypatch)

    changed = guilds.set_custom_design(1, SupportedLanguage.ENGLISH, CustomTemplate.of(PayloadKind.EMBED, "", []))

    assert changed is not None and (changed.custom, changed.shown_design) == (None, MessageDesign.CONTAINER)


#
#                                       WHAT DISCORD SAYS ABOUT A SERVER
#


def _asking(
    answer: str | None = "From Discord", *, community: bool = True
) -> tuple[StatsService, MagicMock, SimpleNamespace]:
    """A service whose client has a server in its cache without a description, while Discord answers `answer`."""
    guild = _guild()
    guild.description, guild.features = None, ["COMMUNITY"] if community else []
    client = MagicMock()
    client.get_guild.return_value = guild
    client.fetch_guild = AsyncMock(return_value=SimpleNamespace(description=answer))
    return StatsService(client), client, guild


# noinspection PyTypeChecker
async def test_the_description_the_cached_server_does_not_have_is_asked_for_and_kept() -> None:
    service, client, guild = _asking()
    assert service.refresh(guild).description is None  # type: ignore[arg-type]

    await service.load_description(1)

    client.fetch_guild.assert_awaited_once_with(1, with_counts=False)
    counted = service.get(1)
    assert counted is not None and counted.description == "From Discord"
    assert service.refresh(guild).description == "From Discord"  # type: ignore[arg-type]  # (counting again keeps it)
    guild.features = []  # no community server any more: it has no description then
    assert service.refresh(guild).description is None  # type: ignore[arg-type]


@pytest.mark.parametrize(("community", "cached"), [(False, True), (True, False)])
async def test_only_a_community_server_in_the_cache_is_asked_for_its_description(community: bool, cached: bool) -> None:
    service, client, guild = _asking(community=community)
    client.get_guild.return_value = guild if cached else None

    await service.load_description(1)

    client.fetch_guild.assert_not_awaited()


# noinspection PyTypeChecker
@pytest.mark.parametrize("error", [HTTPException(MagicMock(status=500), "down"), OSError("no network")])
async def test_a_description_that_cannot_be_asked_for_changes_nothing(error: Exception) -> None:
    service, client, guild = _asking()
    counted = service.refresh(guild)  # type: ignore[arg-type]
    client.fetch_guild.side_effect = error

    await service.load_description(1)

    assert service.get(1) == counted


async def test_a_server_that_left_is_not_counted_again_by_the_answer() -> None:
    service, _, _ = _asking()

    await service.load_description(1)  # it was never counted, or left while Discord was asked

    assert service.get(1) is None


# noinspection PyUnresolvedReferences
async def test_the_descriptions_are_asked_for_one_after_the_other(monkeypatch: pytest.MonkeyPatch) -> None:
    service, client, _ = _asking()
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)

    await service.load_descriptions([1, 2], pause_seconds=0.5)

    assert client.fetch_guild.await_count == 2
    assert [call.args[0] for call in pause.await_args_list] == [0.5, 0.5]

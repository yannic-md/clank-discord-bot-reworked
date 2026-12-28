from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from discord import Status

from features.global_chat.common.registry import GuildConfig, GuildRegistry
from features.global_chat.common.server_profile import (
    DescriptionProblem,
    description_problem,
    invite_visible,
    normalise_description,
    shown_description,
    shown_invite,
    shown_server,
)
from features.global_chat.common.stats import ServerStats, StatsService
from features.global_chat.config import SERVER_DESCRIPTION_MAX_LENGTH, SHOWN_DESCRIPTION_MAX_LENGTH
from tests.global_chat.runtime_support import connect

LINK: str = "https://discord.gg/abc"


def _stats(description: str | None = None, *, community: bool = False) -> ServerStats:
    return ServerStats(1, "Home", None, 10, 1, description, community=community)


def _config(**fields: Any) -> GuildConfig:
    """A connected server whose admins did not choose anything yet."""
    config = connect(SimpleNamespace(registry=GuildRegistry()), 1, 10, invite_public=None)
    return replace(config, **fields)


def test_a_description_is_stored_as_one_line() -> None:
    assert normalise_description("  All about \n\n games  ") == "All about games"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("All about games", None),
        ("x" * SERVER_DESCRIPTION_MAX_LENGTH, None),
        ("x" * (SERVER_DESCRIPTION_MAX_LENGTH + 1), DescriptionProblem.TOO_LONG),
        ("hi <@123>", DescriptionProblem.SPECIAL),
        ("<#12> is ours", DescriptionProblem.SPECIAL),
        ("<@&3>", DescriptionProblem.SPECIAL),
        ("<:kek:12345> memes", DescriptionProblem.SPECIAL),
        ("<a:kek:12345>", DescriptionProblem.SPECIAL),
        ("since <t:1700000000:R>", DescriptionProblem.SPECIAL),
        ("try </global-chat:99>", DescriptionProblem.SPECIAL),
        ("@everyone welcome", DescriptionProblem.SPECIAL),
        ("@HERE", DescriptionProblem.SPECIAL),
        ("join discord.gg/abc", DescriptionProblem.LINK),
        ("see https://x.example", DescriptionProblem.LINK),
        ("visit example.com", DescriptionProblem.LINK),
    ],
)
def test_what_a_description_may_not_have(text: str, problem: DescriptionProblem | None) -> None:
    assert description_problem(text) is problem


@pytest.mark.parametrize(
    ("chosen", "community", "visible"),
    [(None, False, False), (None, True, True), (True, False, True), (False, True, False)],
)
def test_the_invite_is_shown_as_the_admins_chose_and_else_only_by_community_servers(
    chosen: bool | None, community: bool, visible: bool
) -> None:
    config = _config(invite_public=chosen)

    assert invite_visible(config, _stats(community=community)) is visible
    assert shown_invite(config, _stats(community=community)) == (LINK if visible else None)


def test_a_server_that_is_not_counted_or_not_connected_shows_no_invite() -> None:
    assert shown_invite(_config(), None) is None
    assert shown_invite(None, _stats(community=True)) is None


def test_the_own_description_goes_before_the_one_discord_has_which_goes_before_nothing() -> None:
    assert shown_description(_config(description="Ours"), _stats("From Discord")) == "Ours"
    assert shown_description(_config(), _stats("From Discord")) == "From Discord"
    assert shown_description(None, _stats("From Discord")) == "From Discord"
    assert shown_description(_config(), _stats()) is None
    assert shown_description(_config(), None) is None
    assert shown_description(_config(description=""), _stats("From Discord")) is None  # deleted: not that of Discord either


def test_a_description_of_discord_with_an_address_or_nothing_to_see_is_left_out() -> None:
    assert shown_description(None, _stats("Join https://x.example")) is None
    assert shown_description(None, _stats("\u200b")) is None


def test_a_shown_description_formats_and_pings_nothing_and_is_not_too_long() -> None:
    shown = shown_description(None, _stats("**Loud** @everyone\n<@5>"))
    assert shown is not None
    assert "**" not in shown and "@everyone" not in shown and "<@" not in shown and "\n" not in shown

    long = shown_description(None, _stats("x" * 400))
    assert long is not None and len(long) == SHOWN_DESCRIPTION_MAX_LENGTH


def test_the_statistics_of_a_message_carry_the_description_that_is_shown() -> None:
    assert shown_server(None, None) is None
    counted = shown_server(_config(description="Ours"), _stats("From Discord"))
    assert counted == _stats("Ours")


def test_the_registry_keeps_the_profile_of_a_server() -> None:
    registry = GuildRegistry()
    connect(SimpleNamespace(registry=registry), 1, 10, invite_public=None)

    registry.set_description(1, "Ours")
    registry.set_invite_public(1, False)
    registry.set_webhook_name(1, "Relay")

    config = registry.get(1)
    assert config is not None
    assert (config.description, config.invite_public, config.webhook_name) == ("Ours", False, "Relay")
    assert registry.active() == (config,)
    assert registry.set_description(2, "x") is None
    assert registry.set_invite_public(2, True) is None
    assert registry.set_webhook_name(2, None) is None


# noinspection PyTypeChecker
@pytest.mark.parametrize(("features", "community"), [([], False), (["NEWS", "COMMUNITY"], True)])
def test_counting_a_server_notes_whether_it_is_a_community_server(features: list[str], community: bool) -> None:
    guild = SimpleNamespace(
        id=1,
        name="Home",
        icon=None,
        member_count=1,
        members=[SimpleNamespace(bot=False, status=Status.online)],
        chunked=True,
        description=None,
        features=features,
    )

    assert StatsService(SimpleNamespace()).refresh(guild).community is community  # type: ignore[arg-type]

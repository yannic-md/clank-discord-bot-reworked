import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import Attachment, Colour, PartialEmoji, Webhook

from core.enums.language import SupportedLanguage
from features.misc.builder import tasks
from features.misc.builder.channels import resolve_selected_channel

# noinspection PyProtectedMember
from features.misc.builder.discord_errors import _subject
from features.misc.builder.session import WebhookSender
from features.misc.builder.tasks import run_in_background
from features.misc.builder.validation import (
    build_allowed_mentions,
    convert_to_colour,
    convert_to_emoji,
    format_missing_permissions,
    get_channel_placeholder,
    is_valid_image_attachment,
    is_valid_image_url,
    mentions_everyone_or_role,
)
from features.misc.builder.webhook import find_webhook, identity_kwargs, resolve_send_webhook

ENGLISH = SupportedLanguage.ENGLISH


# ------------------------------------------------------------------ tasks


async def test_a_task_in_the_background_is_kept_alive_until_it_is_done() -> None:
    finished = asyncio.Event()
    release = asyncio.Event()

    async def work() -> None:
        await release.wait()
        finished.set()

    run_in_background(work())
    assert len(tasks._background_tasks) == 1  # a reference is held, so the loop cannot drop the task

    release.set()
    await asyncio.wait_for(finished.wait(), timeout=1)
    await asyncio.sleep(0)

    assert tasks._background_tasks == set()  # and let go of when it is over


# ------------------------------------------------------------------ channels


async def test_a_channel_that_is_cached_is_not_fetched() -> None:
    channel = MagicMock()
    selected = SimpleNamespace(resolve=lambda: channel, fetch=AsyncMock())

    assert await resolve_selected_channel(selected) is channel  # type: ignore[arg-type]
    selected.fetch.assert_not_awaited()


async def test_a_channel_that_is_not_cached_is_fetched() -> None:
    channel = MagicMock()
    selected = SimpleNamespace(resolve=lambda: None, fetch=AsyncMock(return_value=channel))

    assert await resolve_selected_channel(selected) is channel  # type: ignore[arg-type]


# ------------------------------------------------------------------ the subject of a refused message


def test_the_subject_of_a_problem_is_the_last_known_part_of_its_path() -> None:
    assert _subject(ENGLISH, "components.0.components.2.emoji.name") != "name"  # a part the catalog knows


def test_a_path_the_catalog_knows_nothing_about_is_named_by_its_last_part() -> None:
    assert _subject(ENGLISH, "foo.0.bar") == "bar"
    assert _subject(ENGLISH, "12") == "12"  # nothing but numbers: the path itself


# ------------------------------------------------------------------ colours and emoji


@pytest.mark.parametrize("text", ["", "   "])
def test_an_empty_colour_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="empty colour"):
        convert_to_colour(text)


def test_colours_come_in_several_notations() -> None:
    assert convert_to_colour("#5865F2") == Colour(0x5865F2)
    assert convert_to_colour("5865F2") == Colour(0x5865F2)  # a bare hex number
    assert convert_to_colour("rgb(88, 101, 242)") == Colour(0x5865F2)
    assert convert_to_colour("rgba(88, 101, 242, 0.5)") == Colour(0x5865F2)  # the alpha is ignored


def test_a_colour_component_beyond_255_is_refused() -> None:
    with pytest.raises(ValueError, match="out of range"):
        convert_to_colour("rgba(300, 0, 0, 1)")


def _guild(*emoji_ids: int) -> MagicMock:
    guild: Any = MagicMock(spec=discord.Guild)
    guild.emojis = tuple(SimpleNamespace(id=emoji_id) for emoji_id in emoji_ids)
    return guild


def test_an_emoji_of_the_server_or_a_standard_emoji_is_taken() -> None:
    custom = "<:wave:123456789012345678>"

    assert convert_to_emoji(custom, _guild(123456789012345678)) == custom
    assert convert_to_emoji("👋", _guild()) == "👋"


@pytest.mark.parametrize("text", ["", "   ", "text", "<:wave:123456789012345678>", "<not an emoji>"])
def test_what_is_no_usable_emoji_is_none(text: str) -> None:
    assert convert_to_emoji(text, _guild(999)) is None  # an emoji of another server is no choice either


def test_an_emoji_that_cannot_be_read_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(value: str) -> PartialEmoji:
        raise ValueError(value)

    monkeypatch.setattr(PartialEmoji, "from_str", staticmethod(refuse))

    assert convert_to_emoji("<:wave:123456789012345678>", _guild(123456789012345678)) is None


# ------------------------------------------------------------------ images


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://example.com/a.png", True),
        ("https://example.com/a.JPEG?size=2", True),
        ("https://example.com/a.txt", False),
        ("https://example.com/a", False),
        ("not a url", False),
        ("https://bl4cklist/a.png", False),  # no dot in the host
        ("", False),
    ],
)
def test_an_image_url_is_a_well_formed_url_that_ends_like_an_image(url: str, expected: bool) -> None:
    assert is_valid_image_url(url) is expected


@pytest.mark.parametrize(
    ("content_type", "filename", "expected"),
    [
        ("image/png", "a.bin", True),
        (None, "photo.WEBP", True),
        ("text/plain", "photo.gif", True),
        ("text/plain", "a.txt", False),
        (None, "a", False),
    ],
)
def test_an_attachment_is_an_image_by_its_type_or_by_its_name(
    content_type: str | None, filename: str, expected: bool
) -> None:
    attachment = MagicMock(spec=Attachment)
    attachment.content_type = content_type
    attachment.filename = filename

    assert is_valid_image_attachment(attachment) is expected


# ------------------------------------------------------------------ mentions and permissions


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("hello @everyone", True),
        ("@here now", True),
        ("ping <@&123>", True),
        ("hi <@123> and <@!456>", False),
        ("plain", False),
    ],
)
def test_a_text_that_pings_everyone_or_a_role_is_found(text: str, expected: bool) -> None:
    assert mentions_everyone_or_role(text) is expected


def test_the_channel_is_named_by_where_the_command_was_started() -> None:
    channel = SimpleNamespace(id=5, mention="<#5>")

    here = get_channel_placeholder(ENGLISH, channel, 5)  # type: ignore[arg-type]
    elsewhere = get_channel_placeholder(ENGLISH, channel, 6)  # type: ignore[arg-type]

    assert "<#5>" not in here and "<#5>" in elsewhere


def test_missing_permissions_are_listed_by_their_names_in_capitals() -> None:
    text = format_missing_permissions(ENGLISH, ["made_up_flag", "other_flag"])

    assert text == "MADE_UP_FLAG, OTHER_FLAG"  # a name the catalog does not know is kept as it is


@pytest.mark.parametrize("may_ping", [True, False])
def test_pinging_everyone_follows_the_permission_of_the_member(may_ping: bool) -> None:
    channel = MagicMock()
    channel.permissions_for.return_value = SimpleNamespace(mention_everyone=may_ping)

    mentions = build_allowed_mentions(channel, MagicMock())

    assert mentions.everyone is may_ping and mentions.roles is may_ping
    assert mentions.users is True and mentions.replied_user is False


# ------------------------------------------------------------------ webhooks


def _text_channel(*webhooks: object) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = 10
    channel.webhooks = AsyncMock(return_value=list(webhooks))
    channel.create_webhook = AsyncMock(return_value="created")
    return channel


def _hook(name: str, owner_id: int | None) -> SimpleNamespace:
    return SimpleNamespace(name=name, user=SimpleNamespace(id=owner_id) if owner_id is not None else None)


def _bot() -> SimpleNamespace:
    return SimpleNamespace(id=99, name="Clank")


async def test_a_webhook_of_the_wanted_name_is_reused() -> None:
    wanted = _hook("Welcome", 5)
    channel = _text_channel(_hook("Other", 99), wanted)

    assert await find_webhook(channel, "Welcome", _bot()) is wanted  # type: ignore[arg-type, comparison-overlap]
    channel.create_webhook.assert_not_awaited()


async def test_a_webhook_of_the_bot_is_reused_when_the_name_matches_none() -> None:
    mine = _hook("Whatever", 99)
    channel = _text_channel(_hook("Other", 5), _hook("Orphan", None), mine)

    assert await find_webhook(channel, "Welcome", _bot()) is mine  # type: ignore[arg-type, comparison-overlap]
    assert await find_webhook(channel, None, _bot()) is mine  # type: ignore[arg-type, comparison-overlap]


async def test_a_webhook_is_created_under_the_wanted_name_or_the_name_of_the_bot() -> None:
    channel = _text_channel(_hook("Other", 5))

    assert await find_webhook(channel, "Welcome", _bot()) == "created"  # type: ignore[arg-type]
    assert channel.create_webhook.await_args_list[-1].kwargs == {"name": "Welcome"}
    await find_webhook(channel, None, _bot())  # type: ignore[arg-type]
    assert channel.create_webhook.await_args_list[-1].kwargs == {"name": "Clank"}
    await find_webhook(channel, None, None)
    assert channel.create_webhook.await_args_list[-1].kwargs == {"name": "Embed Builder"}


async def test_a_thread_uses_the_webhooks_of_its_channel() -> None:
    parent = _text_channel()
    thread = MagicMock(spec=discord.Thread)
    thread.parent = parent

    assert await find_webhook(thread, "Welcome", _bot()) == "created"  # type: ignore[arg-type]
    parent.create_webhook.assert_awaited_once()


async def test_a_channel_that_cannot_have_webhooks_is_refused() -> None:
    with pytest.raises(ValueError, match="does not support webhooks"):
        await find_webhook(MagicMock(spec=discord.CategoryChannel), "x", _bot())  # type: ignore[arg-type]

    orphan = MagicMock(spec=discord.Thread)
    orphan.parent = None
    with pytest.raises(ValueError, match="does not support webhooks"):
        await find_webhook(orphan, "x", _bot())  # type: ignore[arg-type]


async def test_a_pasted_webhook_url_is_used_as_it_is(monkeypatch: pytest.MonkeyPatch) -> None:
    from_url = MagicMock(return_value="from url")
    monkeypatch.setattr(Webhook, "from_url", from_url)
    sender = WebhookSender(username="X", webhook_url="https://discord.com/api/webhooks/1/abc", explicit_url=True)

    result: Any = await resolve_send_webhook(MagicMock(), _text_channel(), sender)

    assert result == "from url"
    assert from_url.call_args_list[-1].args[0] == "https://discord.com/api/webhooks/1/abc"


async def test_a_found_webhook_is_only_trusted_for_the_channel_it_was_found_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Webhook, "from_url", MagicMock(return_value="from url"))
    sender = WebhookSender(username="X", webhook_url="https://discord.com/api/webhooks/1/abc", validated_channel_id=10)
    client = MagicMock()
    client.user = _bot()

    assert await resolve_send_webhook(client, _text_channel(), sender) == "from url"  # the same channel

    other = _text_channel()
    other.id = 11
    assert await resolve_send_webhook(client, other, sender) == "created"  # another one: found or created again


async def test_a_sender_without_a_webhook_gets_one_found_or_created() -> None:
    client = MagicMock()
    client.user = _bot()

    assert await resolve_send_webhook(client, _text_channel(), WebhookSender(username="X")) == "created"


def test_only_what_the_sender_set_overrides_the_webhook() -> None:
    channel = MagicMock(spec=discord.Thread)

    kwargs = identity_kwargs(WebhookSender(username="Name", avatar_url="https://example.com/a.png"), channel)
    bare = identity_kwargs(WebhookSender(), _text_channel())

    assert kwargs == {"username": "Name", "avatar_url": "https://example.com/a.png", "thread": channel}
    assert all(value is discord.utils.MISSING for value in bare.values())

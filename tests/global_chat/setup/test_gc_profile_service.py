import io
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import HTTPException
from discord.utils import MISSING
from PIL import Image

from features.global_chat.safety.guards import Verdict
from features.global_chat.setup import profile_service, webhook_identity
from features.global_chat.setup.chat_webhook import (
    WEBHOOK_NAME,
    complete_identity,
    find_or_create_chat_webhook,
    give_identity,
)
from features.global_chat.setup.setup_service import set_up
from features.global_chat.setup.webhook_identity import (
    IdentityProblem,
    WebhookIdentity,
    avatar_png,
    name_problem,
    read_avatar,
)
from features.misc.builder.media_check import IMAGE_MAX_BYTES
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime
from tests.global_chat.setup.test_gc_setup_service import Env

PNG_SIGNATURE: bytes = b"\x89PNG\r\n\x1a\n"


def _picture(width: int = 400, height: int = 300) -> bytes:
    written = io.BytesIO()
    Image.new("RGB", (width, height), (200, 40, 40)).save(written, "PNG")
    return written.getvalue()


def _upload(data: bytes, *, size: int | None = None) -> SimpleNamespace:
    return SimpleNamespace(size=len(data) if size is None else size, read=AsyncMock(return_value=data))


def _bot() -> MagicMock:
    bot = MagicMock(id=1)
    bot.display_avatar.replace.return_value.read = AsyncMock(return_value=b"bot-picture")
    return bot


def _refusal() -> HTTPException:
    return HTTPException(SimpleNamespace(status=400, reason="Bad Request"), {"code": 50035, "message": "Invalid"})


#
#                                       NAME AND PICTURE
#


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("Relay", None),
        ("x" * 80, None),
        ("x" * 81, IdentityProblem.NAME_TOO_LONG),
        ("My Discord bot", IdentityProblem.NAME_FORBIDDEN),
        ("CLYDE", IdentityProblem.NAME_FORBIDDEN),
        ("everyone", IdentityProblem.NAME_FORBIDDEN),
    ],
)
def test_which_names_a_webhook_may_have(name: str, problem: IdentityProblem | None) -> None:
    assert name_problem(name) is problem


def test_a_picture_becomes_a_small_square_png() -> None:
    made = avatar_png(_picture())

    assert made.startswith(PNG_SIGNATURE)
    with Image.open(io.BytesIO(made)) as image:
        assert image.size == (256, 256)


def test_a_picture_with_too_many_pixels_is_not_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webhook_identity, "_MAX_SOURCE_PIXELS", 100)

    with pytest.raises(ValueError, match="too many pixels"):
        avatar_png(_picture(20, 20))


# noinspection PyTypeChecker
async def test_an_upload_that_is_a_picture_is_made_ready() -> None:
    read = await read_avatar(_upload(_picture()))  # type: ignore[arg-type]

    assert isinstance(read, bytes) and read.startswith(PNG_SIGNATURE)


# noinspection PyTypeChecker
@pytest.mark.parametrize(
    ("upload", "problem"),
    [
        (_upload(b"x", size=IMAGE_MAX_BYTES + 1), IdentityProblem.PICTURE_TOO_LARGE),
        (_upload(b"just text"), IdentityProblem.NOT_A_PICTURE),
        (_upload(PNG_SIGNATURE + b"broken"), IdentityProblem.NOT_A_PICTURE),
    ],
)
async def test_an_upload_that_cannot_be_the_picture(upload: SimpleNamespace, problem: IdentityProblem) -> None:
    assert await read_avatar(upload) is problem  # type: ignore[arg-type]


# noinspection PyTypeChecker
async def test_an_upload_that_cannot_be_read_is_no_picture() -> None:
    upload = SimpleNamespace(size=3, read=AsyncMock(side_effect=_refusal()))

    assert await read_avatar(upload) is IdentityProblem.NOT_A_PICTURE  # type: ignore[arg-type]


#
#                                       THE WEBHOOK
#


# noinspection PyTypeChecker
async def test_a_webhook_gets_the_name_and_picture_of_the_server() -> None:
    webhook = SimpleNamespace(edit=AsyncMock())

    await give_identity(webhook, WebhookIdentity("Relay", b"own-picture"), _bot())  # type: ignore[arg-type]

    assert last_await(webhook.edit).kwargs == {
        "name": "Relay",
        "avatar": b"own-picture",
        "reason": "Global-Chat profile",
        "prefer_auth": False,
    }


# noinspection PyTypeChecker
async def test_a_webhook_without_a_choice_gets_those_of_the_bot() -> None:
    webhook = SimpleNamespace(edit=AsyncMock())

    await give_identity(webhook, WebhookIdentity(), _bot())  # type: ignore[arg-type]

    sent = last_await(webhook.edit).kwargs
    assert (sent["name"], sent["avatar"]) == (WEBHOOK_NAME, b"bot-picture")


# noinspection PyTypeChecker
async def test_a_webhook_keeps_its_picture_when_the_one_of_the_bot_cannot_be_loaded() -> None:
    webhook = SimpleNamespace(edit=AsyncMock())
    bot = _bot()
    bot.display_avatar.replace.return_value.read = AsyncMock(side_effect=_refusal())

    await give_identity(webhook, WebhookIdentity("Relay"), bot)  # type: ignore[arg-type]

    assert last_await(webhook.edit).kwargs["avatar"] is MISSING


def _hook(webhook_id: int, name: str, avatar: str | None = "a picture") -> SimpleNamespace:
    user = SimpleNamespace(id=1)
    return SimpleNamespace(id=webhook_id, name=name, user=user, token="token", avatar=avatar, edit=AsyncMock())


def _channel(*webhooks: SimpleNamespace) -> MagicMock:
    channel = MagicMock()
    channel.webhooks = AsyncMock(return_value=list(webhooks))
    channel.create_webhook = AsyncMock(return_value="made")
    return channel


async def test_the_webhook_the_chat_had_is_taken_again_however_it_is_called_now() -> None:
    renamed, other = _hook(7, "Relay"), _hook(8, WEBHOOK_NAME)

    found: object = await find_or_create_chat_webhook(_channel(other, renamed), _bot(), known_id=7)

    assert found is renamed
    renamed.edit.assert_not_awaited()


@pytest.mark.parametrize(("name", "known_id"), [("Global-Chat", 7), (WEBHOOK_NAME, None)])
async def test_a_webhook_of_the_chat_without_any_picture_gets_the_one_of_the_bot(name: str, known_id: int | None) -> None:
    bare = _hook(7, name, avatar=None)

    found: object = await find_or_create_chat_webhook(_channel(bare), _bot(), known_id=known_id)

    assert found is bare
    sent = last_await(bare.edit).kwargs
    assert (sent["name"], sent["avatar"]) == (WEBHOOK_NAME, b"bot-picture")


# noinspection PyTypeChecker
async def test_a_webhook_that_cannot_get_its_picture_is_used_as_it_is() -> None:
    bare = _hook(7, WEBHOOK_NAME, avatar=None)
    bare.edit.side_effect = _refusal()

    found: object = await complete_identity(bare, WebhookIdentity(), _bot())  # type: ignore[arg-type]

    assert found is bare


async def test_a_webhook_that_was_not_the_chats_before_gets_the_identity_of_the_server() -> None:
    hook = _hook(8, WEBHOOK_NAME)

    found: object = await find_or_create_chat_webhook(
        _channel(hook), _bot(), known_id=7, identity=WebhookIdentity("Relay", b"own-picture")
    )

    assert found is hook
    assert last_await(hook.edit).kwargs["name"] == "Relay"


async def test_a_new_webhook_is_made_with_the_identity_of_the_server() -> None:
    channel = _channel(_hook(8, "Embed Builder"))

    await find_or_create_chat_webhook(channel, _bot(), identity=WebhookIdentity("Relay", b"own-picture"))

    sent = last_await(channel.create_webhook).kwargs
    assert (sent["name"], sent["avatar"]) == ("Relay", b"own-picture")


async def test_setting_the_chat_up_again_brings_the_identity_of_the_server_along(monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(monkeypatch)
    connect(env.runtime, 1, 10)
    env.runtime.registry.set_webhook_name(1, "Relay")
    env.webhook_avatar.return_value = b"own-picture"

    await set_up(env.runtime, env.guild, env.channel)

    sent = last_await(env.find_webhook).kwargs
    assert sent == {"known_id": 101, "identity": WebhookIdentity("Relay", b"own-picture")}
    env.webhook_avatar.assert_awaited_once_with(1)


async def test_a_server_that_is_new_has_no_identity_to_bring(monkeypatch: pytest.MonkeyPatch) -> None:
    env = Env(monkeypatch)

    await set_up(env.runtime, env.guild, env.channel)

    assert last_await(env.find_webhook).kwargs == {"known_id": None, "identity": WebhookIdentity()}
    env.webhook_avatar.assert_not_awaited()


#
#                                       CHANGES OF THE PROFILE
#


class Stored:
    """The repository functions of the profile, faked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.description, self.invite, self.identity = AsyncMock(), AsyncMock(), AsyncMock()
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(profile_service, "set_guild_description", self.description)
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(profile_service, "set_guild_invite_public", self.invite)
        # noinspection PyUnresolvedReferences
        monkeypatch.setattr(profile_service, "set_guild_webhook_identity", self.identity)
        self.runtime: Any = make_runtime()
        connect(self.runtime, 1, 10, invite_public=None)


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> Stored:
    return Stored(monkeypatch)


async def test_a_description_is_stored_as_one_line_and_an_empty_one_deletes_it(stored: Stored) -> None:
    assert await profile_service.write_description(stored.runtime, 1, " All about \n games ", 5) is None
    assert stored.runtime.registry.get(1).description == "All about games"
    stored.description.assert_awaited_once_with(1, "All about games")

    assert await profile_service.write_description(stored.runtime, 1, "   ", 5) is None
    assert stored.runtime.registry.get(1).description == ""  # (deleted, which is another thing than never touched)
    assert last_await(stored.description).args == (1, "")


async def test_a_description_that_cannot_be_used_is_not_stored(stored: Stored) -> None:
    problem = await profile_service.write_description(stored.runtime, 1, "discord.gg/abc", 5)

    assert problem is not None and problem.value == "link"
    stored.description.assert_not_awaited()


async def test_a_check_of_the_texts_of_the_chat_can_turn_a_description_down(stored: Stored) -> None:
    check = AsyncMock(return_value=Verdict("blocked", {}))
    stored.runtime.actions.text_checks.append(check)

    problem = await profile_service.write_description(stored.runtime, 1, "Bad words", 5)

    assert problem is not None and problem.value == "blocked"
    check.assert_awaited_once_with("Bad words", 5)
    stored.description.assert_not_awaited()


async def test_the_choice_about_the_invite_is_stored(stored: Stored) -> None:
    await profile_service.choose_invite(stored.runtime, 1, True)

    stored.invite.assert_awaited_once_with(1, True)
    assert stored.runtime.registry.get(1).invite_public is True


# noinspection PyUnresolvedReferences
@pytest.mark.parametrize("refused", [False, True])
async def test_the_webhook_is_changed_and_then_stored(
    stored: Stored, monkeypatch: pytest.MonkeyPatch, refused: bool
) -> None:
    give = AsyncMock(side_effect=_refusal() if refused else None)
    monkeypatch.setattr(profile_service, "give_identity", give)
    webhook = object()
    monkeypatch.setattr(profile_service, "Webhook", SimpleNamespace(partial=MagicMock(return_value=webhook)))
    identity = WebhookIdentity("Relay", b"own-picture")

    problem = await profile_service.change_identity(stored.runtime, stored.runtime.registry.get(1), identity)

    assert last_await(give).args[:2] == (webhook, identity)
    if refused:
        assert problem is IdentityProblem.REFUSED
        stored.identity.assert_not_awaited()
        assert stored.runtime.registry.get(1).webhook_name is None
    else:
        assert problem is None
        stored.identity.assert_awaited_once_with(1, "Relay", b"own-picture")
        assert stored.runtime.registry.get(1).webhook_name == "Relay"

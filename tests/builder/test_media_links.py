from datetime import UTC, datetime, timedelta

import aiohttp
import pytest

from features.misc.builder import media_links

# noinspection PyProtectedMember
from features.misc.builder.media_links import _discord_signature_expired, _is_reachable, unreachable_image_urls

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def _signed(expiry: datetime, *, host: str = "cdn.discordapp.com") -> str:
    return f"https://{host}/attachments/1/2/image.png?ex={int(expiry.timestamp()):x}&is=abc&hm=def"


# ------------------------------------------------------------------ the expiry in the URL itself


def test_a_signed_url_that_ran_out_is_expired_and_one_that_did_not_is_not() -> None:
    assert _discord_signature_expired(_signed(NOW - timedelta(hours=1)), now=NOW) is True
    assert _discord_signature_expired(_signed(NOW + timedelta(hours=1)), now=NOW) is False
    assert _discord_signature_expired(_signed(NOW - timedelta(hours=1), host="media.discordapp.net"), now=NOW) is True


def test_a_url_that_cannot_tell_is_left_to_a_request() -> None:
    assert _discord_signature_expired("https://example.com/a.png?ex=ffffffff", now=NOW) is None  # not Discord's
    assert _discord_signature_expired("https://cdn.discordapp.com/attachments/1/2/a.png", now=NOW) is None  # unsigned
    assert _discord_signature_expired(_signed(datetime(2020, 1, 1, tzinfo=UTC)), now=NOW) is None  # before signing existed
    assert _discord_signature_expired(_signed(NOW + timedelta(days=800)), now=NOW) is None  # far too far ahead


# ------------------------------------------------------------------ one request


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status


class _Request:
    """What `session.head(...)` returns: an async context manager around a response - or around a failure."""

    def __init__(self, outcome: int | BaseException) -> None:
        self.outcome = outcome

    async def __aenter__(self) -> _Response:
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return _Response(self.outcome)

    async def __aexit__(self, *_: object) -> None:
        return None


class _Session:
    def __init__(self, outcomes: dict[str, int | BaseException]) -> None:
        self.outcomes = outcomes
        self.asked: list[str] = []

    def head(self, url: str, *, allow_redirects: bool) -> _Request:
        assert allow_redirects is False
        self.asked.append(url)
        return _Request(self.outcomes[url])


@pytest.mark.parametrize(
    ("outcome", "reachable"),
    [
        (200, True),
        (301, True),
        (399, True),
        (404, False),
        (500, False),
        (aiohttp.ClientError(), False),
        (TimeoutError(), False),
    ],
)
async def test_a_url_is_reachable_if_it_answers_below_400(outcome: int | BaseException, reachable: bool) -> None:
    session = _Session({"https://example.com/a.png": outcome})

    assert await _is_reachable(session, "https://example.com/a.png") is reachable  # type: ignore[arg-type]


# ------------------------------------------------------------------ many urls


class _SessionContext:
    """Stands in for `aiohttp.ClientSession(...)` as the async context manager `unreachable_image_urls` opens."""

    def __init__(self, session: _Session) -> None:
        self.session = session

    def __call__(self, **kwargs: object) -> _SessionContext:
        return self

    async def __aenter__(self) -> _Session:
        return self.session

    async def __aexit__(self, *exc_info: object) -> None:
        return None


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> _Session:
    session = _Session({})
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(aiohttp, "ClientSession", _SessionContext(session))
    return session


async def test_signed_urls_are_judged_by_their_expiry_and_only_other_urls_are_asked_for(network: _Session) -> None:
    expired = _signed(datetime.now(UTC) - timedelta(hours=1))
    valid = _signed(datetime.now(UTC) + timedelta(hours=1))
    network.outcomes = {"https://example.com/alive.png": 200, "https://example.com/dead.png": 404}

    result = await unreachable_image_urls([expired, valid, "https://example.com/alive.png", "https://example.com/dead.png"])

    assert result == [expired, "https://example.com/dead.png"]
    assert network.asked == ["https://example.com/alive.png", "https://example.com/dead.png"]  # not the signed ones


async def test_nothing_is_asked_for_when_every_url_is_signed(network: _Session) -> None:
    assert await unreachable_image_urls([_signed(datetime.now(UTC) + timedelta(hours=1))]) == []
    assert network.asked == []


async def test_no_urls_are_no_problem(network: _Session) -> None:
    assert await unreachable_image_urls([]) == []


async def test_only_the_first_urls_are_looked_at(network: _Session) -> None:
    urls = [f"https://example.com/{number}.png" for number in range(media_links._MAX_URLS_TO_PROBE + 10)]
    network.outcomes = dict.fromkeys(urls, 404)

    result = await unreachable_image_urls(urls)

    assert result == urls[: media_links._MAX_URLS_TO_PROBE]

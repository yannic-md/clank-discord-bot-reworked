from dataclasses import dataclass
from typing import Any

from discord import Colour, SeparatorSpacing
from discord.ui import Container, LayoutView, Section, Separator, TextDisplay, Thumbnail

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import code_span
from features.global_chat.common.sanitize import shorten
from features.global_chat.config import (
    QUEUE_ACCENT_COLOUR,
    QUEUE_BUSY_ACCENT_COLOUR,
    QUEUE_BUSY_ETA_SECONDS,
    QUEUE_BUSY_PENDING,
    QUEUE_FULL_ACCENT_COLOUR,
    QUEUE_LOAD_IMAGE_URL,
    QUEUE_MAX_ETA_SECONDS,
    QUEUE_MAX_PENDING,
    QUEUE_MESSAGE_IMAGE_URL,
    QUEUE_OWN_MESSAGES_SHOWN,
)
from features.global_chat.delivery.metrics import MetricsSnapshot


@dataclass(frozen=True, slots=True)
class OwnMessage:
    """A message of the user that is still on its way: what it says, its place in the line and how far it is."""

    text: str
    position: int
    """1 = the message that came first of all that wait."""
    done: int
    """The servers that were dealt with (the copy was sent, or could not be)."""
    total: int


def _text(language: SupportedLanguage, key: str, **variables: Any) -> str:
    return translate(language, f"global_chat.queue.{key}", **variables)


def load_colour(snapshot: MetricsSnapshot) -> int:
    """The colour of the queue message: red when the queue is so full that new messages are held back (the same line the
    intake uses: more than `QUEUE_MAX_ETA_SECONDS` to go, or `QUEUE_MAX_PENDING` deliveries waiting), yellow when it is
    busy (more than `QUEUE_BUSY_ETA_SECONDS` to go, or `QUEUE_BUSY_PENDING` deliveries waiting), blue otherwise."""
    eta: float | None = snapshot.eta_seconds
    if snapshot.pending >= QUEUE_MAX_PENDING or (eta is not None and eta > QUEUE_MAX_ETA_SECONDS):
        return QUEUE_FULL_ACCENT_COLOUR
    if snapshot.pending >= QUEUE_BUSY_PENDING or (eta is not None and eta > QUEUE_BUSY_ETA_SECONDS):
        return QUEUE_BUSY_ACCENT_COLOUR
    return QUEUE_ACCENT_COLOUR


def eta_text(language: SupportedLanguage, seconds: float) -> str:
    """How long it takes, as a sentence: seconds below a minute, minutes (rounded up) above."""
    if seconds < 60:
        return _text(language, "load.eta.seconds", count=max(1, round(seconds)))
    return _text(language, "load.eta.minutes", count=-(-round(seconds) // 60))


def _load_lines(language: SupportedLanguage, snapshot: MetricsSnapshot, messages: int, servers: int) -> list[str]:
    """What the queue says about how busy it is: how many messages wait, how long it takes and how fast it is."""
    lines: list[str] = [_text(language, "load.heading")]
    if messages == 0:
        return [*lines, _text(language, "load.empty")]

    server_word: str = _text(language, "load.server_word", count=servers)
    lines.append(_text(language, "load.waiting", count=messages, servers=servers, server_word=server_word))
    lines.append("")
    if snapshot.eta_seconds is None:
        lines.append(_text(language, "load.eta_unknown"))
    else:
        lines.append(eta_text(language, snapshot.eta_seconds))
        lines.append(_text(language, "load.speed", rate=f"{snapshot.throughput:.1f}"))
    return lines


def _own_lines(language: SupportedLanguage, own: list[OwnMessage]) -> list[str]:
    """What the queue says about the messages of the user: where they are in the line and how far they are - at most
    `QUEUE_OWN_MESSAGES_SHOWN` of them (the oldest), each one followed by a blank line. The heading says "message" or
    "messages" as many as there are."""
    heading: str = _text(language, "own.heading", count=len(own))
    if not own:
        return [heading, _text(language, "own.none")]

    entries: list[str] = [
        _text(
            language,
            "own.line",
            text=code_span(shorten_text(message.text)),
            position=message.position,
            done=message.done,
            total=message.total,
            server_word=_text(language, "load.server_word", count=message.total),
        )
        for message in own[:QUEUE_OWN_MESSAGES_SHOWN]
    ]
    return [heading, "\n\n".join(entries)]


def queue_view(
    language: SupportedLanguage, snapshot: MetricsSnapshot, own: list[OwnMessage], *, messages: int, servers: int
) -> LayoutView:
    """What the queue page of `/global-chat` shows: how busy the chat is (how many messages wait for `servers` servers,
    how long it takes, how fast it is) and where the messages of the user are in the line.

    `messages` is how many messages are on their way to the servers - not how many deliveries that makes. The bar at the
    side shows how busy the chat is (see `load_colour`).
    """
    container: Container = Container(accent_colour=Colour(load_colour(snapshot)))
    container.add_item(TextDisplay(_text(language, "title")))
    container.add_item(TextDisplay(_text(language, "intro")))
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    container.add_item(
        Section(
            TextDisplay("\n".join(_load_lines(language, snapshot, messages, servers))),
            accessory=Thumbnail(QUEUE_LOAD_IMAGE_URL, description=_text(language, "load.alt")),
        )
    )
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    container.add_item(
        Section(
            TextDisplay("\n".join(_own_lines(language, own))),
            accessory=Thumbnail(QUEUE_MESSAGE_IMAGE_URL, description=_text(language, "own.alt")),
        )
    )

    view: LayoutView = LayoutView(timeout=None)
    view.add_item(container)
    return view


def shorten_text(content: str) -> str:
    """A message as a few words, to tell the user's messages apart."""
    return shorten(" ".join(content.split()), 40) or "…"

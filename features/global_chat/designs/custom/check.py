from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.sanitize import present
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import CUSTOM_MIN_MESSAGE_CHARS, MAX_LEVEL
from features.global_chat.delivery.outgoing import OutgoingFile, OutgoingMessage
from features.global_chat.designs.custom.renderer import (
    DesignEmpty,
    DesignTooLong,
    DesignTooMany,
    compose_custom,
    embed_slots,
)
from features.global_chat.designs.custom.variables import (
    ONCE_VARIABLES,
    PICTURE_VARIABLES,
    REQUIRED,
    TEXT_VARIABLES,
    picture_name,
    used_variables,
    visible_variables,
)
from features.global_chat.message_flow.model import (
    BotIdentity,
    ChatAuthor,
    ChatMessage,
    InviteCard,
    LinkCard,
    ReplyPreview,
)
from features.global_chat.rules.rules import has_buttons
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.interactive.outgoing.payload import template_nodes

# the longest names Discord allows, and a text that cannot be taken for one of the template
_NAME: str = "W" * 32
_SERVER_NAME: str = "W" * 100
_MARKER: str = "§"
_PICTURE_URL: str = "https://cdn.discordapp.com/embed/avatars/3.png"
_HUGE: int = 10_000_000


class DesignProblem(StrEnum):
    """Why a template cannot be the design of a server."""

    EMPTY = "empty"
    INTERACTIVE = "interactive"
    """It has buttons or dropdowns: a message of the chat cannot be clicked."""
    UNKNOWN = "unknown"
    """It has placeholders that do not exist: they would stay in every message as they are."""
    PICTURE_IN_TEXT = "picture_in_text"
    """A placeholder for a picture stands in a text."""
    DUPLICATE = "duplicate"
    """A part of the message has more than one place."""
    MISSING = "missing"
    """Something every design has to show is not there."""
    HIDDEN = "hidden"
    """It is there, but only where nobody sees it: in code, in a spoiler or behind a link."""
    TOO_LONG = "too_long"
    TOO_MANY = "too_many"


REFUSALS: dict[type[Exception], DesignProblem] = {
    DesignTooLong: DesignProblem.TOO_LONG,
    DesignTooMany: DesignProblem.TOO_MANY,
    DesignEmpty: DesignProblem.EMPTY,
}
"""What to tell when the longest message cannot even be put together."""


@dataclass(frozen=True, slots=True)
class DesignFinding:
    """A problem and the placeholders it is about."""

    problem: DesignProblem
    names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Part:
    """A text (or the address of a picture) of a template and whether it is shown (not in a spoiler)."""

    value: str
    shown: bool = True


def _container_parts(nodes: Sequence[ComponentNode], shown: bool = True) -> tuple[list[_Part], list[_Part]]:
    """The texts and the picture addresses of components."""
    texts: list[_Part] = []
    pictures: list[_Part] = []
    for node in nodes:
        visible: bool = shown and not node.spoiler
        if node.kind is ComponentKind.TEXT_DISPLAY:
            texts.append(_Part(node.content, visible))
            if node.thumbnail_url:
                pictures.append(_Part(node.thumbnail_url, visible and not node.thumbnail_spoiler))
        pictures.extend(_Part(item.media_url, visible and not item.spoiler) for item in node.gallery_items)
        inner_texts, inner_pictures = _container_parts(node.children, visible)
        texts.extend(inner_texts)
        pictures.extend(inner_pictures)
    return texts, pictures


def _embed_parts(template: CustomTemplate) -> tuple[list[_Part], list[_Part]]:
    """The texts and the picture addresses of the embeds and of the message above them."""
    entries = [entry for entry in template.data if isinstance(entry, dict)]
    texts: list[_Part] = [_Part(template.content)] if template.content else []
    texts.extend(_Part(slot.text) for slot in embed_slots(entries))

    pictures: list[_Part] = []
    for entry in entries:
        for part, key in (("thumbnail", "url"), ("image", "url"), ("author", "icon_url"), ("footer", "icon_url")):
            owner = entry.get(part)
            if isinstance(owner, dict) and owner.get(key):
                pictures.append(_Part(str(owner[key])))
    return texts, pictures


def _parts(template: CustomTemplate) -> tuple[list[_Part], list[_Part]]:
    """The texts and the picture addresses of a template."""
    if template.kind is PayloadKind.CONTAINER:
        return _container_parts(template_nodes(template.data)[0])
    return _embed_parts(template)


def _required(texts: list[_Part], pictures: list[_Part]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The required parts that are not there, and those that are there but that nobody sees (see `REQUIRED`)."""
    used = {name for part in texts for name in used_variables(part.value)}
    used.update(present(picture_name(part.value) for part in pictures))
    seen = {name for part in texts if part.shown for name in visible_variables(part.value)}
    seen.update(present(picture_name(part.value) for part in pictures if part.shown))
    missing = tuple(name for name, names in REQUIRED if used.isdisjoint(names))
    hidden = tuple(name for name, names in REQUIRED if name not in missing and seen.isdisjoint(names))
    return missing, hidden


def required_state(template: CustomTemplate) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """What of `REQUIRED` `template` is missing, and what it has only where nobody sees it."""
    return _required(*_parts(template))


def check_design(template: CustomTemplate, language: SupportedLanguage) -> DesignFinding | None:
    """Whether `template` can be the design of a server - or why not.

    Every template has to show what every other design shows (see `REQUIRED`) where it is seen, know only placeholders
    that exist, and leave a message of `CUSTOM_MIN_MESSAGE_CHARS` characters - with everything else a message can bring -
    within what Discord takes.
    """
    data = template.data
    if has_buttons(data):
        return DesignFinding(DesignProblem.INTERACTIVE)
    texts, pictures = _parts(template)
    if not texts and not pictures:
        return DesignFinding(DesignProblem.EMPTY)

    used: list[str] = [name for part in texts for name in used_variables(part.value)]
    unknown = [name for name in used if name not in TEXT_VARIABLES and name not in PICTURE_VARIABLES]
    if unknown:
        return DesignFinding(DesignProblem.UNKNOWN, tuple(dict.fromkeys(unknown)))
    in_text = [name for name in used if name in PICTURE_VARIABLES]
    if in_text:
        return DesignFinding(DesignProblem.PICTURE_IN_TEXT, tuple(dict.fromkeys(in_text)))
    twice = [name for name in ONCE_VARIABLES if used.count(name) > 1]
    # ({reply} holds both of its halves)
    if "reply" not in twice and "reply" in used and ("reply.title" in used or "reply.text" in used):
        twice.append("reply")
    if twice:
        return DesignFinding(DesignProblem.DUPLICATE, tuple(twice))

    missing, hidden = _required(texts, pictures)
    if missing:
        return DesignFinding(DesignProblem.MISSING, missing)
    if hidden:
        return DesignFinding(DesignProblem.HIDDEN, hidden)

    return _check_room(template, language)


def _check_room(template: CustomTemplate, language: SupportedLanguage) -> DesignFinding | None:
    """Whether the longest message there can be still fits."""
    try:
        shown: OutgoingMessage = compose_custom(_largest_message(), language, template)
    except (DesignTooLong, DesignTooMany, DesignEmpty) as error:
        return DesignFinding(REFUSALS[type(error)])

    wanted: str = _MARKER * CUSTOM_MIN_MESSAGE_CHARS
    if not any(wanted in text for text in _shown_texts(shown)):
        return DesignFinding(DesignProblem.TOO_LONG)
    return None


def _shown_texts(message: OutgoingMessage) -> list[str]:
    """Every text of a message that is sent."""
    texts: list[str] = [message.content or ""]
    for embed in message.embeds:
        texts.append(embed.description or "")
        texts.extend(str(item.value) for item in embed.fields)
    if message.view is not None:
        texts.extend(str(getattr(item, "content", "")) for item in message.view.walk_children())
    return texts


def _largest_message() -> ChatMessage:
    """A message with everything one can bring, each as long as it can be."""
    link: str = "https://example.org/" + "a" * 100
    return ChatMessage(
        message_id=1,
        # (a name is longer than a mention, the last level has the longest number, and one just reached says so)
        author=ChatAuthor(10**18, _NAME, _PICTURE_URL, _NAME.lower(), nicknamed=True, level=MAX_LEVEL, level_up=True),
        content=_MARKER * CUSTOM_MIN_MESSAGE_CHARS,
        origin=ServerStats(1, _SERVER_NAME, _PICTURE_URL, _HUGE, _HUGE, None, _HUGE),
        invite_url="https://discord.gg/" + "w" * 16,
        files=tuple(OutgoingFile(f"media-{number}.png", b"") for number in range(10)),
        reply=ReplyPreview(_NAME, "W" * 100),
        cards=(
            LinkCard(link, "W" * 100, "youtube", _PICTURE_URL),
            LinkCard(link, "W" * 100),
            InviteCard("https://discord.gg/" + "w" * 16, _SERVER_NAME, _HUGE, _HUGE),
        ),
        bot=BotIdentity(10**18, _NAME),
    )

import logging
from dataclasses import dataclass
from enum import StrEnum
from logging import Logger

from discord import Colour, Embed, MediaGalleryItem, SeparatorSpacing
from discord.ui import Container, Item, MediaGallery, Separator, TextDisplay

from core.db.repositories.global_chat.counter_repository import add_to_counter, get_counter
from core.db.repositories.global_chat.rules_repository import RulesRecord, delete_rules, list_rules, save_rules
from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.ids import utc_now
from features.global_chat.config import (
    RULES_ACCENT_COLOUR,
    RULES_EMBED_MAX_COUNT,
    RULES_IMAGE_URL,
    RULES_TEMPLATE_MAX_COMPONENTS,
    RULES_TEMPLATE_MAX_TEXT,
    RULES_VERSION,
)
from features.misc.builder.embed.util.templates import rebuild_embed
from features.misc.builder.interactive.outgoing.payload import container_view

logger: Logger = logging.getLogger("discord")

RULES_REVISION: str = "rules_revision"
"""The counter that counts how often the Global-Team made everybody accept the rules again (see `RulesBook.version`)."""

RULE_KEYS: tuple[str, ...] = ("respect", "spam", "promo", "nsfw", "sensitive")
"""The built-in rules in the order they are shown; the texts are `global_chat.rules.items.<key>`. The built-in text is the
default of the rules command and of the verification of a new user - until the Global-Team replaces it."""


def rules_text(language: SupportedLanguage) -> str:
    """The built-in rules in `language`: a line about the team that watches over them, then the rules as a numbered list."""
    lines: list[str] = [translate(language, "global_chat.rules.intro")]
    lines.extend(
        f"{number}. {translate(language, f'global_chat.rules.items.{key}')}" for number, key in enumerate(RULE_KEYS, start=1)
    )
    return "\n\n".join(lines)


def rules_container(language: SupportedLanguage) -> Container:
    """The built-in rules in a container: the title, a line, the rules and, below another line, their picture."""
    container: Container = Container(accent_colour=Colour(RULES_ACCENT_COLOUR))
    container.add_item(TextDisplay(translate(language, "global_chat.rules.title")))
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    container.add_item(TextDisplay(rules_text(language)))
    container.add_item(Separator(spacing=SeparatorSpacing.large))
    container.add_item(MediaGallery(MediaGalleryItem(RULES_IMAGE_URL)))
    return container


class RulesProblem(StrEnum):
    """Why a template cannot be the rules."""

    EMPTY = "empty"
    INTERACTIVE = "interactive"
    """It has buttons or dropdowns: the rules are read, nothing can be clicked in them."""
    TOO_LONG = "too_long"
    TOO_MANY = "too_many"
    TOO_MANY_EMBEDS = "too_many_embeds"


def _same(text: str) -> str:
    """The texts of a template are shown as they are: it has no variables to fill in."""
    return text


def has_buttons(node: object) -> bool:
    """Whether the stored components of a template hold a button, a dropdown or a row of them."""
    if isinstance(node, dict):
        return node.get("kind") in ("action_row", "button", "select") or "button" in node or has_buttons(list(node.values()))
    if isinstance(node, list):
        return any(has_buttons(value) for value in node)
    return False


def rebuilt_embeds(data: list[dict[str, object]]) -> list[Embed]:
    """The embeds that were stored, as far as they can be rebuilt - made anew every time."""
    embeds: list[Embed] = []
    for entry in data:
        try:
            embeds.append(rebuild_embed(entry))
        except KeyError, TypeError, ValueError, AttributeError:  # whatever a hand-edited or old embed breaks on
            logger.warning("global-chat: skipping an unrebuildable embed of the rules", exc_info=True)
    return embeds


@dataclass(frozen=True, slots=True)
class RulesEmbeds:
    """Rules made with the embed builder, as a message of embeds shows them."""

    content: str
    """The text of the message, above the embeds (may be empty)."""
    embeds: list[Embed]


def check_embeds(content: str, data: list[dict[str, object]]) -> RulesProblem | None:
    """Whether a message of embeds can be the rules - or why not. It has to fit, together with the introduction and the
    tutorial of the verification prompt, into what Discord allows for one message (10 embeds, 6000 characters of them)."""
    embeds: list[Embed] = rebuilt_embeds(data)
    if not embeds and not content.strip():
        return RulesProblem.EMPTY
    if len(embeds) > RULES_EMBED_MAX_COUNT:
        return RulesProblem.TOO_MANY_EMBEDS
    if len(content) + sum(len(embed) for embed in embeds) > RULES_TEMPLATE_MAX_TEXT:
        return RulesProblem.TOO_LONG
    return None


def check_rules(kind: RulesKind, content: str, components: list[dict[str, object]]) -> RulesProblem | None:
    """Whether what the builder handed over can be the rules - or why not."""
    return check_embeds(content, components) if kind is RulesKind.EMBED else check_template(components)


def check_template(data: list[dict[str, object]]) -> RulesProblem | None:
    """Whether the stored components of a container can be the rules - or why not. They have to fit, together with the rest
    of the verification prompt, into what Discord allows for one message (4000 characters of text, 40 components)."""
    if not data:
        return RulesProblem.EMPTY
    if has_buttons(data):
        return RulesProblem.INTERACTIVE

    view = container_view(data, _same)
    if view is None:
        return RulesProblem.EMPTY
    if sum(len(item.content) for item in view.walk_children() if isinstance(item, TextDisplay)) > RULES_TEMPLATE_MAX_TEXT:
        return RulesProblem.TOO_LONG
    if sum(1 for _ in view.walk_children()) > RULES_TEMPLATE_MAX_COMPONENTS:
        return RulesProblem.TOO_MANY
    return None


class RulesBook:
    """The rules of the Global-Chat: the built-in text, or - in a language the Global-Team replaced - rules they built.

    Every place that shows the rules (the rules command, the verification of a new user) takes them from here, so they
    cannot differ. The replaced rules are kept in memory; the version tells the verification when everybody has to accept the
    rules again.
    """

    def __init__(self) -> None:
        """Start with the built-in rules in every language (see `load`)."""
        self._replaced: dict[SupportedLanguage, RulesRecord] = {}
        self.revision: int = 0
        """How often the Global-Team made everybody accept the rules again."""

    @property
    def version(self) -> int:
        """The version of the rules a user must have accepted: it goes up when the Global-Team asks for a new acceptance."""
        return RULES_VERSION + self.revision

    async def load(self) -> None:
        """Read the replaced rules and the version from the database."""
        self._replaced = {record.language: record for record in await list_rules()}
        self.revision = await get_counter(RULES_REVISION)

    def replaced(self, language: SupportedLanguage) -> RulesRecord | None:
        """The rules that replaced the built-in text in `language`, if there are any."""
        return self._replaced.get(language)

    def embeds(self, language: SupportedLanguage) -> RulesEmbeds | None:
        """The rules in `language` as a message of embeds (made anew every time) if the Global-Team made them with the embed
        builder and something of them can be rebuilt; `None` if they are anything else."""
        record: RulesRecord | None = self._replaced.get(language)
        if record is None or record.kind is not RulesKind.EMBED:
            return None

        embeds: list[Embed] = rebuilt_embeds(record.components)
        return RulesEmbeds(record.content, embeds) if embeds or record.content.strip() else None

    def items(self, language: SupportedLanguage) -> list[Item]:
        """The rules in `language` as components, made anew every time: the container the Global-Team built, or the built-in
        text (also if it cannot be rebuilt any more). Rules made of embeds are shown as embeds: see `embeds`."""
        record: RulesRecord | None = self._replaced.get(language)
        view = None
        if record is not None and record.kind is RulesKind.CONTAINER:
            view = container_view(record.components, _same)
        components: list[Item] = []
        if view is not None:
            components.extend(view.children)
        else:
            components.append(rules_container(language))
        return components

    async def replace(
        self,
        language: SupportedLanguage,
        *,
        kind: RulesKind,
        content: str,
        components: list[dict[str, object]],
        set_by: int,
        require_reacceptance: bool,
    ) -> None:
        """Show rules the Global-Team built as the rules in `language` - and, if asked, make everybody accept them again."""
        record = RulesRecord(language, kind, content, components, set_by, utc_now())
        await save_rules(record)
        self._replaced[language] = record
        if require_reacceptance:
            await self._bump()

    async def reset(self, language: SupportedLanguage, *, require_reacceptance: bool) -> bool:
        """Show the built-in rules in `language` again. Returns `False` if they were not replaced."""
        removed: bool = await delete_rules(language)
        self._replaced.pop(language, None)
        if removed and require_reacceptance:
            await self._bump()
        return removed

    async def _bump(self) -> None:
        await add_to_counter(RULES_REVISION, 1)
        self.revision += 1

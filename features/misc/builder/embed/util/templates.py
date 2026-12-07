import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from logging import Logger

from discord import Embed

from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord

logger: Logger = logging.getLogger("discord")


@dataclass(frozen=True, slots=True)
class EmbedTemplate:
    """A saved embed-builder draft, as the builder screens consume it.

    Persisted in the `builder_embed_templates` table (see the template library); the embeds round-trip
    through `Embed.to_dict()` / `Embed.from_dict()`.
    """

    name: str
    icon: str
    content: str
    embeds: list[Embed]
    button_rows: list[list[dict[str, object]]] = field(default_factory=list)
    """The message's button rows, each a list of inline button definitions (see `ItemDraft.to_data`)."""
    dropped_embeds: int = 0
    """How many stored embed payloads could not be rebuilt into a usable `Embed`
    (corrupted JSON structure, hand-edited row, incompatible discord.py change).
    The template still loads with whatever survived; the screen warns about it."""


def _assert_readable(embed: Embed) -> None:
    """Touch every accessor the builder relies on.

    `Embed.from_dict` is lenient - it stores e.g. a non-dict `author` or a
    non-list `fields` verbatim and only blows up when that part is later read
    (`EmbedProxy` doing `dict.update` on a string). Forcing those reads here means
    a structurally broken payload fails in `_to_template`, where it is caught and
    skipped, instead of mid-render on the next screen.
    """
    _ = (
        embed.title,
        embed.description,
        embed.url,
        embed.colour,
        embed.timestamp,
        embed.author.name,
        embed.author.icon_url,
        embed.footer.text,
        embed.footer.icon_url,
        embed.image.url,
        embed.thumbnail.url,
        [(embed_field.name, embed_field.value, embed_field.inline) for embed_field in embed.fields],
    )


def rebuild_embed(data: object) -> Embed:
    """Rebuild an embed from its stored dict, rejecting data the builder cannot handle."""
    embed = Embed.from_dict(data)  # type: ignore[arg-type]
    _assert_readable(embed)
    return embed


def template_from_record(record: EmbedTemplateRecord) -> EmbedTemplate:
    """Convert a stored record into a template, dropping embeds that cannot be rebuilt."""
    embeds: list[Embed] = []
    dropped: int = 0

    for data in record.embeds_data:
        try:
            embeds.append(rebuild_embed(data))
        except KeyError, TypeError, ValueError, AttributeError:  # whatever a hand-edited or old embed breaks on
            dropped += 1
            logger.warning("embed-builder: skipping unrebuildable embed in template %r", record.name, exc_info=True)

    return EmbedTemplate(
        name=record.name,
        icon=record.icon,
        content=record.content,
        embeds=embeds,
        button_rows=record.rows_data,
        dropped_embeds=dropped,
    )


def embed_image_urls(embeds: Iterable[Embed]) -> list[str]:
    """Every distinct `http(s)` image/icon URL referenced across `embeds`, in first-seen order.

    These are the uploaded attachments a template restores. Discord serves uploads
    behind signed, expiring URLs, so a URL stored in a template weeks ago may no
    longer resolve - `unreachable_image_urls` checks which.
    """
    seen: set[str] = set()
    urls: list[str] = []

    for embed in embeds:
        candidates = (embed.image.url, embed.thumbnail.url, embed.author.icon_url, embed.footer.icon_url)
        for url in candidates:
            if url and url.startswith(("http://", "https://")) and url not in seen:
                seen.add(url)
                urls.append(url)

    return urls

from dataclasses import dataclass
from datetime import UTC, datetime

from discord.utils import format_dt

from core.db.repositories.template_library import usage_repository
from core.enums.language import SupportedLanguage
from features.misc.builder.formatting import format_number
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.interactive.outgoing.template_text import embed_slots
from features.misc.builder.interactive.outgoing.variables import find_variables
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateCatalog
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.operations import transfer
from features.misc.builder.library.ui.picker import SCOPE_EMOJIS

MAX_LISTED_VARIABLES: int = 8
"""How many variables of a template the screen names; the rest is only counted."""
_TEXT_KEYS: tuple[str, ...] = ("content", "thumbnail_description")


@dataclass(frozen=True, slots=True)
class TemplateDetails:
    """What is known about a template once its payload is loaded."""

    entry: LibraryEntry
    parts: int
    """How many embeds an embed template has - how many components a container template has."""
    length: int
    """How many characters of text it holds, in all of its texts together."""
    known: tuple[str, ...]
    """The variables of its texts that are filled in when a message action sends it."""
    unknown: tuple[str, ...]
    """What looks like a variable but is none - mostly a typo, which is never replaced."""
    has_actions: bool
    """Whether it has buttons or dropdowns that run actions."""
    places: int
    """How many places keep a snapshot of it."""


def _container_texts(nodes: object) -> list[str]:
    """The texts of stored container components - the text of every text display, the descriptions of thumbnails and of the
    items of galleries - wherever they sit."""
    texts: list[str] = []
    for node in nodes if isinstance(nodes, list) else []:
        if not isinstance(node, dict):
            continue
        for key in _TEXT_KEYS:
            text = node.get(key)  # (a loop and not a comprehension: not every type checker narrows `text` in one)
            if isinstance(text, str) and text:
                texts.append(text)
        items = node.get("items") if node.get("kind") == "media_gallery" else None
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            description = item.get("description")
            if isinstance(description, str) and description:
                texts.append(description)
        texts += _container_texts(node.get("children"))
    return texts


def _count_components(nodes: object) -> int:
    """How many stored container components there are, those inside containers included."""
    return sum(
        1 + _count_components(node.get("children"))
        for node in (nodes if isinstance(nodes, list) else [])
        if isinstance(node, dict)
    )


async def load_details(requester: Requester, entry: LibraryEntry) -> TemplateDetails | None:
    """The details of a template - or `None` if it cannot be loaded (it is gone, or not the requester's)."""
    record = await service.load_record(requester, entry.key)
    if isinstance(record, LibraryError):
        return None

    payload = service.payload_of(record)
    if isinstance(payload, service.EmbedPayload):
        texts = [payload.content] if payload.content else []
        for stored in payload.embeds:
            texts += [slot.text for slot in embed_slots(stored)]
        parts = len(payload.embeds)
    else:
        texts = _container_texts(payload.components)
        parts = _count_components(payload.components)

    known, unknown = find_variables(texts)
    places = len(await usage_repository.list_usages(entry.kind.value, entry.key.id))
    return TemplateDetails(
        entry=entry,
        parts=parts,
        length=sum(len(text) for text in texts),
        known=tuple(known),
        unknown=tuple(unknown),
        has_actions=transfer.has_interactive_items(record),
        places=places,
    )


def _variables(names: tuple[str, ...]) -> str:
    """Variables as code spans, separated by commas - the first few only."""
    shown = ", ".join(f"`{{{name}}}`" for name in names[:MAX_LISTED_VARIABLES])
    return f"{shown} …" if len(names) > MAX_LISTED_VARIABLES else shown


def _date(moment: datetime | None) -> str:
    """A moment as a date in the reader's own format; a dash if it is not known (the database keeps no zone)."""
    return format_dt(moment.replace(tzinfo=UTC), style="d") if moment is not None else "—"


def details_sections(language: SupportedLanguage, catalog: TemplateCatalog, details: TemplateDetails) -> list[str]:
    """What the screen tells about the template, in two blocks that it sets apart: what the template is (its type, whose
    it is, the folder it is in - if any - and when it was made and changed) and what is in it (how long it is, which
    variables it uses, whether it has actions, and where it is used)."""
    entry = details.entry
    kind = entry.kind
    folder = catalog.folder(entry.folder_id)
    parts = lt(language, f"details.parts.{'embed' if kind is PayloadKind.EMBED else 'container'}", count=details.parts)
    variables = _variables(details.known) or lt(language, "details.no_variables")
    if details.unknown:
        variables += f" · ⚠️ {_variables(details.unknown)}"

    general = [
        lt(language, "details.type", kind=lt(language, f"kind.{kind.value}"), parts=parts),
        lt(
            language,
            "details.owner",
            emoji=SCOPE_EMOJIS[entry.scope],
            owner=lt(language, f"scope.{entry.scope.value}"),
        ),
    ]
    if folder is not None:
        general.append(lt(language, "details.folder", folder=f"{folder.emoji} {folder.name}"))
    general += [
        lt(language, "details.created", date=_date(entry.created_at)),
        lt(language, "details.changed", date=_date(entry.updated_at)),
    ]

    used = lt(language, "details.used", count=details.places) if details.places else lt(language, "details.not_used")
    content = [
        lt(language, "details.length", count=details.length, length=format_number(language, details.length)),
        lt(language, "details.variables", variables=variables),
    ]
    if details.has_actions:
        content.append(lt(language, "details.actions"))
    content.append(lt(language, "details.used_in", used=used))
    return ["\n".join(general), "\n".join(content)]

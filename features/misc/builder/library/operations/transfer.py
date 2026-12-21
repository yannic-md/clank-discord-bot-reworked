import io
import json
from dataclasses import dataclass
from typing import Any

from discord import File, Guild, Interaction

from core.discord_api.limits import MAX_EMBED_COUNT, MAX_IMPORT_BYTES, MAX_MESSAGE_CONTENT
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import MAX_USER_COMPONENTS
from features.misc.builder.container.util.templates import node_to_data, nodes_from_data
from features.misc.builder.container.util.tree import non_empty_nodes, total_cost
from features.misc.builder.embed.util.templates import rebuild_embed
from features.misc.builder.interactive.draft import BUTTONS_PER_ROW, InteractiveLibrary, ItemDraft
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.core.service import ContainerPayload, EmbedPayload, Payload, StoredRecord
from features.misc.builder.session import WebhookSender
from features.misc.builder.templates import DEFAULT_TEMPLATE_ICON, MAX_TEMPLATE_ICON_LENGTH
from features.misc.builder.validation import convert_to_emoji

FORMAT: str = "clank-template"
VERSION: int = 1
MAX_EMBED_ROWS: int = 5
"""How many rows of buttons a message has."""


@dataclass(frozen=True, slots=True)
class ImportedTemplate:
    """A template read from a file: what to save, and how much of the file had to be left out."""

    name: str
    icon: str
    payload: Payload
    left_out: int
    """How many buttons and dropdowns that run actions the file had - they are not imported."""
    dropped: int
    """How many embeds or components of the file were unusable."""


def export_template(record: StoredRecord) -> bytes:
    """The template as the bytes of a file."""
    payload = service.payload_of(record)
    body: dict[str, object]
    if isinstance(payload, EmbedPayload):
        kind = "embed"
        body = {"content": payload.content, "embeds": payload.embeds, "rows": payload.rows}
    else:
        kind = "container"
        body = {"components": payload.components}

    document = {
        "format": FORMAT,
        "version": VERSION,
        "kind": kind,
        "name": record.name,
        "icon": record.icon,
        "payload": body,
    }
    return json.dumps(document, indent=2, ensure_ascii=False).encode("utf-8")


def export_file_name(record: StoredRecord) -> str:
    """A name for the file of a template, safe for any file system."""
    cleaned = "".join(character if character.isalnum() or character in "-_" else "-" for character in record.name)
    return f"{cleaned.strip('-')[:50] or 'template'}.json"


async def send_export(
    interaction: Interaction, language: SupportedLanguage, requester: Requester, entry: LibraryEntry
) -> LibraryError | None:
    """Answer the interaction with the template as a file - in a message only the person sees - which says how to import
    it again. This is what every "export" does, on every screen. The reason it cannot be sent (it is gone, or no longer
    the person's), if there is one: the interaction is not answered then."""
    record = await service.load_record(requester, entry.key)
    if isinstance(record, LibraryError):
        return record

    data = export_template(record)
    await interaction.response.send_message(
        lt(language, "export.done", name=entry.name),
        file=File(io.BytesIO(data), filename=export_file_name(record)),
        ephemeral=True,
    )
    return None


def _interactive_count(node: object) -> int:
    """How many buttons or dropdowns that run actions (everything that is not a link) the stored data holds."""
    if isinstance(node, dict):
        own = 1 if node.get("kind") in ("button", "select") else 0
        return own + sum(_interactive_count(value) for value in node.values())
    if isinstance(node, list):
        return sum(_interactive_count(value) for value in node)
    return 0


def has_interactive_items(record: StoredRecord) -> bool:
    """Whether a stored template holds buttons or dropdowns that run actions (not just links)."""
    payload = service.payload_of(record)
    return _interactive_count(payload.rows if isinstance(payload, EmbedPayload) else payload.components) > 0


class _ImportContext:
    """What rebuilding the components of a file needs - like a builder session, but one that only takes link buttons (as
    a custom sender does)."""

    def __init__(self) -> None:
        """Start with nothing."""
        self.library: InteractiveLibrary = InteractiveLibrary()
        self.webhook: WebhookSender = WebhookSender(username="-")
        self._next_id: int = 1

    def new_id(self) -> int:
        """Hand out the next unused node id."""
        node_id = self._next_id
        self._next_id += 1
        return node_id


def _embed_payload(body: dict[str, Any]) -> tuple[EmbedPayload, int] | None:
    """The sanitized payload of an embed template, and how many embeds were unusable - or `None` if nothing is left."""
    content = body.get("content")
    stored = body.get("embeds")
    raw_rows = body.get("rows")
    embeds: list[dict[str, object]] = []
    dropped = 0
    for entry in stored[:MAX_EMBED_COUNT] if isinstance(stored, list) else []:
        try:
            embeds.append(dict(rebuild_embed(entry).to_dict()))
        except KeyError, TypeError, ValueError, AttributeError:  # whatever a hand-made embed breaks on
            dropped += 1

    rows: list[list[dict[str, object]]] = []
    for raw_row in raw_rows[:MAX_EMBED_ROWS] if isinstance(raw_rows, list) else []:
        row: list[dict[str, object]] = []
        for item in raw_row[:BUTTONS_PER_ROW] if isinstance(raw_row, list) else []:
            draft = ItemDraft.from_data(0, item)
            if draft is not None and draft.is_link:  # (a loop: not every editor narrows `draft` in a comprehension)
                row.append(draft.to_data())
        if row:
            rows.append(row)

    text = content[:MAX_MESSAGE_CONTENT] if isinstance(content, str) else ""
    if not embeds and not text.strip():
        return None
    return EmbedPayload(text, embeds, rows), dropped


def _container_payload(body: dict[str, Any]) -> tuple[ContainerPayload, int] | None:
    """The sanitized payload of a container template, and how many components were unusable - or `None` if nothing is
    left."""
    stored = body.get("components")
    context = _ImportContext()
    nodes, dropped = nodes_from_data(context, stored if isinstance(stored, list) else [])
    nodes = non_empty_nodes(nodes)
    if not nodes or total_cost(nodes) > MAX_USER_COMPONENTS:
        return None
    return ContainerPayload([node_to_data(node, context.library) for node in nodes]), dropped


def import_template(data: bytes, guild: Guild) -> ImportedTemplate | LibraryError:
    """The template a file holds - rebuilt and sanitized - or the reason it cannot be used."""
    if len(data) > MAX_IMPORT_BYTES:
        return LibraryError.IMPORT_TOO_LARGE
    try:
        document = json.loads(data.decode("utf-8"))
    except UnicodeDecodeError, ValueError, RecursionError:
        return LibraryError.IMPORT_INVALID
    if not isinstance(document, dict) or document.get("format") != FORMAT or document.get("version") != VERSION:
        return LibraryError.IMPORT_INVALID

    raw_name, raw_icon, body = document.get("name"), document.get("icon"), document.get("payload")
    name = service.clean_name(raw_name) if isinstance(raw_name, str) else None
    if name is None or not isinstance(body, dict):
        return LibraryError.IMPORT_INVALID

    icon = DEFAULT_TEMPLATE_ICON
    if isinstance(raw_icon, str) and len(raw_icon) <= MAX_TEMPLATE_ICON_LENGTH:
        icon = convert_to_emoji(raw_icon, guild) or DEFAULT_TEMPLATE_ICON  # a custom emoji of another server is no use

    kind = document.get("kind")
    built: tuple[Payload, int] | None
    if kind == "embed":
        built = _embed_payload(body)
    elif kind == "container":
        built = _container_payload(body)
    else:
        return LibraryError.IMPORT_INVALID
    if built is None:
        return LibraryError.IMPORT_EMPTY

    payload, dropped = built
    return ImportedTemplate(name, icon, payload, _interactive_count(body), dropped)

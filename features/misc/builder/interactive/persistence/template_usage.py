import copy
from typing import Any

from core.db.repositories.interactive_builder.interactive_item_repository import (
    get_item as get_item,  # (the tests change them here)
)
from core.db.repositories.interactive_builder.interactive_item_repository import update_item_config as update_item_config
from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.draft import ItemDraft
from features.misc.builder.interactive.messages import t
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.library.core.models import TemplateKey
from features.misc.builder.library.operations import usage
from features.misc.builder.library.operations.usage import Snapshot

MODULE: str = "interactive"
"""What the usages of message actions are recorded under."""
_PREFIX: str = "item:"


def reference_of(item_id: int) -> str:
    """The place of a stored item, as it is recorded."""
    return f"{_PREFIX}{item_id}"


def used_templates(draft: ItemDraft) -> list[TemplateKey]:
    """The templates whose snapshot the actions of an item (or of the options of a dropdown) keep, once each."""
    keys: dict[TemplateKey, None] = {}
    for config in draft.configs():
        for action in config.actions:
            payload = action.payload
            if payload is not None and payload.template_id is not None and payload.kind is not PayloadKind.TEXT:
                keys[TemplateKey(payload.kind, payload.template_id)] = None
    return list(keys)


async def record_item_usages(draft: ItemDraft, *, item_id: int, guild_id: int) -> None:
    """Tell the library which templates the stored item keeps a snapshot of - replacing what it told before."""
    reference = reference_of(item_id)
    await usage.forget_references(MODULE, reference)
    for key in used_templates(draft):
        await usage.record_usage(key, guild_id, MODULE, reference)


def _replace_snapshots(node: Any, key: TemplateKey, snapshot: Snapshot) -> bool:
    """Replace, anywhere in the stored config, the payloads that are a snapshot of the template `key`; whether any was."""
    changed = False
    if isinstance(node, dict):
        if node.get("kind") == key.kind.value and node.get("template_id") == key.id and "data" in node:
            node["data"] = snapshot.data
            node["template_name"] = snapshot.name
            if key.kind is PayloadKind.EMBED:
                node["text"] = snapshot.content
            return True
        for value in node.values():
            changed = _replace_snapshots(value, key, snapshot) or changed
    elif isinstance(node, list):
        for value in node:
            changed = _replace_snapshots(value, key, snapshot) or changed
    return changed


def refreshed_payload(payload: MessagePayload, snapshot: Snapshot) -> MessagePayload:
    """The payload with the snapshot of the template in place of the one it kept."""
    text = snapshot.content if snapshot.kind is PayloadKind.EMBED else payload.text
    return MessagePayload(text, payload.kind, snapshot.name, snapshot.data, payload.template_id)


class InteractiveUsageProvider:
    """Tells the template library about the message actions of stored buttons, dropdowns and forms."""

    module: str = MODULE

    async def describe(self, reference: str, language: SupportedLanguage) -> str | None:
        """What the stored item is - a link to its message - or `None` if it is gone."""
        record = await get_item(self._item_id(reference))
        if record is None:
            return None

        link = (
            f"https://discord.com/channels/{record.guild_id}/{record.channel_id}/{record.message_id}"
            if record.channel_id is not None and record.message_id is not None
            else "—"
        )
        return t(language, f"template_usage.{record.kind}", link=link)

    async def refresh(self, reference: str, key: TemplateKey, snapshot: Snapshot) -> bool:
        """Put the snapshot into the actions of the stored item that keep one of the template."""
        item_id = self._item_id(reference)
        record = await get_item(item_id)
        if record is None:
            return False

        config = copy.deepcopy(record.config_data)  # what was read stays as it is
        if not _replace_snapshots(config, key, snapshot):
            return False
        await update_item_config(item_id, config)
        return True

    @staticmethod
    def _item_id(reference: str) -> int:
        """The id of the item a recorded place stands for (0, which no item has, for anything else)."""
        number = reference.removeprefix(_PREFIX)
        return int(number) if number.isascii() and number.isdecimal() else 0

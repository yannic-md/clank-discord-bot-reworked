from dataclasses import dataclass
from typing import Protocol

from core.db.repositories.template_library import usage_repository
from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import service
from features.misc.builder.library.core.models import LibraryError, TemplateKey
from features.misc.builder.library.core.permissions import Requester


@dataclass(frozen=True, slots=True)
class Snapshot:
    """What a module stores of a template: the stored payload of the template, and the text of an embed template."""

    kind: PayloadKind
    name: str
    content: str
    data: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class Usage:
    """A place that keeps a snapshot of a template, described for the person who asks."""

    id: int
    module: str
    reference: str
    description: str


class UsageProvider(Protocol):
    """What a module offers the library about the snapshots it keeps."""

    module: str
    """The name the module records its usages under."""

    async def describe(self, reference: str, language: SupportedLanguage) -> str | None:
        """What the place at `reference` is - or `None` if it is gone, which makes the library forget it."""
        ...

    async def refresh(self, reference: str, key: TemplateKey, snapshot: Snapshot) -> bool:
        """Replace the snapshot of the template at `reference` with `snapshot`; whether it changed anything."""
        ...


_PROVIDERS: dict[str, UsageProvider] = {}


def register_provider(provider: UsageProvider) -> None:
    """Let the library ask `provider` about the snapshots of its module."""
    _PROVIDERS[provider.module] = provider


def unregister_provider(module: str) -> None:
    """Stop asking a module (a reload registers it again)."""
    _PROVIDERS.pop(module, None)


async def record_usage(key: TemplateKey, guild_id: int, module: str, reference: str) -> None:
    """Remember that `module` keeps a snapshot of the template at `reference`."""
    await usage_repository.record_usage(key.kind.value, key.id, guild_id, module, reference)


async def forget_references(module: str, reference: str) -> None:
    """Forget what a place of a module used (it stores snapshots anew, or none at all any more)."""
    await usage_repository.delete_usages_of_reference(module, reference)


async def usages_of(key: TemplateKey, language: SupportedLanguage) -> list[Usage]:
    """The places that keep a snapshot of the template. A place that is gone - or of a module nobody answers for any
    more - is forgotten on the way."""
    usages: list[Usage] = []
    for record in await usage_repository.list_usages(key.kind.value, key.id):
        provider = _PROVIDERS.get(record.module)
        description = await provider.describe(record.reference, language) if provider is not None else None
        if description is None:
            await usage_repository.delete_usage(record.id)
            continue
        usages.append(Usage(record.id, record.module, record.reference, description))
    return usages


async def update_everywhere(requester: Requester, key: TemplateKey, language: SupportedLanguage) -> int | LibraryError:
    """Refresh the snapshots of the template - as it is now - everywhere it is used; returns how many places changed."""
    record = await service.load_record(requester, key)
    if isinstance(record, LibraryError):
        return record

    payload = service.payload_of(record)
    snapshot = (
        Snapshot(PayloadKind.EMBED, record.name, payload.content, payload.embeds)
        if isinstance(payload, service.EmbedPayload)
        else Snapshot(PayloadKind.CONTAINER, record.name, "", payload.components)
    )
    refreshed = 0
    for usage in await usages_of(key, language):
        provider = _PROVIDERS[usage.module]
        if await provider.refresh(usage.reference, key, snapshot):
            refreshed += 1
    return refreshed

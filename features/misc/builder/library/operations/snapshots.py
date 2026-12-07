from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.library.core import service
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateScope
from features.misc.builder.library.core.permissions import Requester


async def take_server_snapshot(requester: Requester, entry: LibraryEntry) -> MessagePayload | LibraryError:
    """`take_snapshot` for a module that uses templates: only the templates of the server are for that. What somebody
    keeps for themselves is theirs alone - it follows them to every server and is gone with them - so what others click
    on must not depend on it."""
    if entry.scope is not TemplateScope.SERVER:
        return LibraryError.SERVER_ONLY
    return await take_snapshot(requester, entry)


async def take_snapshot(requester: Requester, entry: LibraryEntry) -> MessagePayload | LibraryError:
    """The message payload that keeps a snapshot of the template - as it is now. A module that stores it keeps working
    when the template is changed or deleted; the payload knows which template it is of, so the library can find it again."""
    record = await service.load_record(requester, entry.key)
    if isinstance(record, LibraryError):
        return record

    payload = service.payload_of(record)
    if isinstance(payload, service.EmbedPayload):
        if not payload.embeds:
            return LibraryError.TEMPLATE_EMPTY
        return MessagePayload(payload.content, PayloadKind.EMBED, record.name, payload.embeds, record.id)

    if not payload.components:
        return LibraryError.TEMPLATE_EMPTY
    return MessagePayload("", PayloadKind.CONTAINER, record.name, payload.components, record.id)

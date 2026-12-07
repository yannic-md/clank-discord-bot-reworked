from dataclasses import dataclass

from core.db.repositories.container_builder import container_template_repository as container_repo
from core.db.repositories.container_builder.container_template_repository import ContainerTemplateRecord
from core.db.repositories.embed_builder import embed_template_repository as embed_repo
from core.db.repositories.embed_builder.embed_template_repository import EmbedTemplateRecord
from core.db.repositories.template_library import (
    folder_repository,
    template_repository,
    usage_repository,
    user_state_repository,
)
from core.db.repositories.template_library.owners import NO_GUILD, NO_USER
from core.db.repositories.template_library.template_repository import TemplateInfo
from core.discord_api.limits import MAX_FOLDER_NAME_LENGTH, MAX_FOLDERS_PER_OWNER

# Both are read in this module - so this is where the tests (and the live suite) change them: they are exported on purpose.
from core.discord_api.limits import MAX_TEMPLATES_PERSONAL as MAX_TEMPLATES_PERSONAL
from core.discord_api.limits import MAX_TEMPLATES_SERVER as MAX_TEMPLATES_SERVER
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.models import (
    Folder,
    LibraryEntry,
    LibraryError,
    TemplateCatalog,
    TemplateKey,
    TemplateScope,
)
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.templates import MAX_TEMPLATE_NAME_LENGTH

type StoredRecord = EmbedTemplateRecord | ContainerTemplateRecord


@dataclass(frozen=True, slots=True)
class EmbedPayload:
    """What an embed template holds: the text of the message, its embeds and its button rows - all as stored."""

    content: str
    embeds: list[dict[str, object]]
    rows: list[list[dict[str, object]]]


@dataclass(frozen=True, slots=True)
class ContainerPayload:
    """What a container template holds: its components as stored."""

    components: list[dict[str, object]]


type Payload = EmbedPayload | ContainerPayload


def scope_of(info: TemplateInfo) -> TemplateScope:
    """Whose a stored template is."""
    return TemplateScope.SERVER if info.guild_id != NO_GUILD else TemplateScope.PERSONAL


def owner_ids(requester: Requester, scope: TemplateScope) -> tuple[int, int]:
    """The `(user_id, guild_id)` columns of what the requester owns in `scope`."""
    if scope is TemplateScope.SERVER:
        return NO_USER, requester.guild_id
    return requester.user_id, NO_GUILD


def _may_see(requester: Requester, user_id: int, guild_id: int) -> bool:
    """Whether a template (or folder) of this owner is one the requester can use."""
    if guild_id == NO_GUILD:
        return user_id == requester.user_id
    return guild_id == requester.guild_id


def _may_edit(requester: Requester, user_id: int, guild_id: int) -> bool:
    """Whether the requester may change a template (or folder) of this owner."""
    if guild_id == NO_GUILD:
        return user_id == requester.user_id
    return guild_id == requester.guild_id and requester.manages_server


def limit_for(scope: TemplateScope) -> int:
    """How many templates one owner of `scope` may have."""
    return MAX_TEMPLATES_SERVER if scope is TemplateScope.SERVER else MAX_TEMPLATES_PERSONAL


def clean_name(name: str, limit: int = MAX_TEMPLATE_NAME_LENGTH) -> str | None:
    """The name without the blanks around it - or `None` if it is empty or longer than `limit`."""
    cleaned = name.strip()
    return cleaned if 0 < len(cleaned) <= limit else None


def payload_kind(payload: Payload) -> PayloadKind:
    """Which kind of template a payload makes."""
    return PayloadKind.EMBED if isinstance(payload, EmbedPayload) else PayloadKind.CONTAINER


async def replaces_template(requester: Requester, scope: TemplateScope, payload: Payload, name: str) -> bool:
    """Whether saving `payload` as `name` for `scope` would replace a template the owner has already - one of the same
    kind with that name (names are not told apart by case). Where the requester may not save for `scope`, nothing is
    replaced: saving is refused."""
    user_id, guild_id = owner_ids(requester, scope)
    cleaned = clean_name(name)
    if cleaned is None or not _may_edit(requester, user_id, guild_id):
        return False
    return await _name_is_taken(requester, scope, payload_kind(payload), cleaned)


def entry_of(info: TemplateInfo, state: user_state_repository.UserStateRecord | None = None) -> LibraryEntry:
    """The entry a stored template is in the library, with what the user keeps for it."""
    return LibraryEntry(
        key=TemplateKey(PayloadKind(info.kind), info.id),
        name=info.name,
        icon=info.icon,
        scope=scope_of(info),
        folder_id=info.folder_id,
        favourite=state.favourite if state is not None else False,
        last_used_at=state.last_used_at if state is not None else None,
        created_at=info.created_at,
        updated_at=info.updated_at,
    )


async def load_catalog(requester: Requester) -> TemplateCatalog:
    """Everything the requester can use in this server: their own templates and folders, and those of the server."""
    infos = await template_repository.list_infos(requester.user_id, requester.guild_id)
    states = {(state.kind, state.template_id): state for state in await user_state_repository.list_states(requester.user_id)}
    folders: list[Folder] = []
    for scope in TemplateScope:
        user_id, guild_id = owner_ids(requester, scope)
        if scope is TemplateScope.SERVER and guild_id == NO_GUILD:
            continue
        folders.extend(
            Folder(record.id, record.name, record.emoji, scope)
            for record in await folder_repository.list_folders(user_id, guild_id)
        )
    return TemplateCatalog(
        user_id=requester.user_id,
        guild_id=requester.guild_id,
        entries=[entry_of(info, states.get((info.kind, info.id))) for info in infos],
        folders=folders,
    )


async def _visible_info(requester: Requester, key: TemplateKey, *, edit: bool = False) -> TemplateInfo | LibraryError:
    """The stored template - if it exists and the requester may use it (or, with `edit`, change it)."""
    info = await template_repository.get_info(key.kind.value, key.id)
    if info is None or not _may_see(requester, info.user_id, info.guild_id):
        return LibraryError.NOT_FOUND
    if edit and not _may_edit(requester, info.user_id, info.guild_id):
        return LibraryError.NO_PERMISSION
    return info


async def get_entry(requester: Requester, key: TemplateKey) -> LibraryEntry | LibraryError:
    """The template as the library lists it, if the requester may use it."""
    info = await _visible_info(requester, key)
    if isinstance(info, LibraryError):
        return info
    states = await user_state_repository.list_states(requester.user_id)
    state = next((s for s in states if (s.kind, s.template_id) == (info.kind, info.id)), None)
    return entry_of(info, state)


async def load_record(requester: Requester, key: TemplateKey) -> StoredRecord | LibraryError:
    """The template with its payload, if the requester may use it."""
    if key.kind is PayloadKind.EMBED:
        embed_record = await embed_repo.get_template(key.id)
        found: StoredRecord | None = embed_record
    else:
        container_record = await container_repo.get_template(key.id)
        found = container_record
    if found is None or not _may_see(requester, found.user_id, found.guild_id):
        return LibraryError.NOT_FOUND
    return found


async def _folder_problem(requester: Requester, scope: TemplateScope, folder_id: int | None) -> LibraryError | None:
    """Why the folder cannot hold a template of `scope` - it has to be one of the same owner - or `None`."""
    if folder_id is None:
        return None
    folder = await folder_repository.get_folder(folder_id)
    if folder is None or owner_ids(requester, scope) != (folder.user_id, folder.guild_id):
        return LibraryError.FOLDER_NOT_FOUND
    return None


async def _name_is_taken(
    requester: Requester, scope: TemplateScope, kind: PayloadKind, name: str, *, except_id: int = 0
) -> bool:
    """Whether the owner has another template of this kind with this name (names are not told apart by case)."""
    user_id, guild_id = owner_ids(requester, scope)
    infos = await template_repository.list_infos(requester.user_id, requester.guild_id)
    return any(
        (info.user_id, info.guild_id) == (user_id, guild_id)
        and info.kind == kind.value
        and info.id != except_id
        and info.name.casefold() == name.casefold()
        for info in infos
    )


async def save_template(
    requester: Requester,
    *,
    scope: TemplateScope,
    name: str,
    icon: str,
    payload: Payload,
    folder_id: int | None = None,
) -> TemplateKey | LibraryError:
    """Save a template - or replace the owner's template of the same name and kind - and return its key.

    A new template counts against the limit of the owner (`MAX_TEMPLATES_PERSONAL`, `MAX_TEMPLATES_SERVER`); replacing
    one does not. The templates of the server may only be saved by those who manage it.
    """
    user_id, guild_id = owner_ids(requester, scope)
    if not _may_edit(requester, user_id, guild_id):
        return LibraryError.NO_PERMISSION

    cleaned = clean_name(name)
    if cleaned is None:
        return LibraryError.NAME_INVALID
    problem = await _folder_problem(requester, scope, folder_id)
    if problem is not None:
        return problem

    kind = payload_kind(payload)
    if not await _name_is_taken(requester, scope, kind, cleaned) and await template_repository.count_owned(
        user_id, guild_id
    ) >= limit_for(scope):
        return LibraryError.LIMIT_REACHED

    if isinstance(payload, EmbedPayload):
        template_id = await embed_repo.upsert_template(
            user_id, guild_id, cleaned, icon, payload.content, payload.embeds, payload.rows, folder_id
        )
    else:
        template_id = await container_repo.upsert_template(user_id, guild_id, cleaned, icon, payload.components, folder_id)
    return TemplateKey(kind, template_id)


def payload_of(record: StoredRecord) -> Payload:
    """The payload of a stored template."""
    if isinstance(record, EmbedTemplateRecord):
        return EmbedPayload(record.content, record.embeds_data, record.rows_data)
    return ContainerPayload(record.components_data)


async def rename_template(requester: Requester, key: TemplateKey, name: str) -> LibraryError | None:
    """Give a template another name; the owner may not have another template of this kind of that name."""
    info = await _visible_info(requester, key, edit=True)
    if isinstance(info, LibraryError):
        return info
    cleaned = clean_name(name)
    if cleaned is None:
        return LibraryError.NAME_INVALID
    if await _name_is_taken(requester, scope_of(info), key.kind, cleaned, except_id=info.id):
        return LibraryError.NAME_TAKEN
    return None if await template_repository.rename_template(key.kind.value, key.id, cleaned) else LibraryError.NAME_TAKEN


async def move_template(requester: Requester, key: TemplateKey, folder_id: int | None) -> LibraryError | None:
    """Put a template into a folder of its owner - or out of every folder (`None`)."""
    info = await _visible_info(requester, key, edit=True)
    if isinstance(info, LibraryError):
        return info
    problem = await _folder_problem(requester, scope_of(info), folder_id)
    if problem is not None:
        return problem
    return None if await template_repository.set_folder(key.kind.value, key.id, folder_id) else LibraryError.NOT_FOUND


async def delete_template(requester: Requester, key: TemplateKey) -> LibraryError | None:
    """Delete a template, together with what the users kept for it and the places remembered as using it."""
    info = await _visible_info(requester, key, edit=True)
    if isinstance(info, LibraryError):
        return info
    if not await template_repository.delete_template(key.kind.value, key.id):
        return LibraryError.NOT_FOUND
    await user_state_repository.delete_states_of_template(key.kind.value, key.id)
    await usage_repository.delete_usages_of_template(key.kind.value, key.id)
    return None


async def copy_name(requester: Requester, scope: TemplateScope, kind: PayloadKind, name: str, suffix: str) -> str:
    """A name for a copy of a template: `name` and `suffix`, cut to fit and - if the owner has that already - numbered."""
    number = 1
    while True:
        tail = f" ({suffix})" if number == 1 else f" ({suffix} {number})"
        candidate = f"{name[: MAX_TEMPLATE_NAME_LENGTH - len(tail)].rstrip()}{tail}"
        if not await _name_is_taken(requester, scope, kind, candidate):
            return candidate
        number += 1


async def duplicate_template(
    requester: Requester,
    key: TemplateKey,
    *,
    scope: TemplateScope | None = None,
    suffix: str = "copy",
    name: str | None = None,
) -> TemplateKey | LibraryError:
    """Copy a template into `scope` (its own, by default) and return the key of the copy. A folder is only kept within
    the same owner. The copy is called `name` - which the owner must not have yet - or, without one, like the template
    with `suffix` behind it."""
    record = await load_record(requester, key)
    if isinstance(record, LibraryError):
        return record
    info = await template_repository.get_info(key.kind.value, key.id)
    if info is None:
        return LibraryError.NOT_FOUND

    target = scope or scope_of(info)
    if name is None:
        name = await copy_name(requester, target, key.kind, record.name, suffix)
    else:
        cleaned = clean_name(name)
        if cleaned is None:
            return LibraryError.NAME_INVALID
        if await _name_is_taken(requester, target, key.kind, cleaned):
            return LibraryError.NAME_TAKEN
        name = cleaned

    folder_id = info.folder_id if target is scope_of(info) else None
    return await save_template(
        requester,
        scope=target,
        name=name,
        icon=record.icon,
        payload=payload_of(record),
        folder_id=folder_id,
    )


async def set_favourite(requester: Requester, key: TemplateKey, favourite: bool) -> LibraryError | None:
    """Make a template one of the requester's favourites - or not."""
    info = await _visible_info(requester, key)
    if isinstance(info, LibraryError):
        return info
    await user_state_repository.set_favourite(requester.user_id, key.kind.value, key.id, favourite)
    return None


async def mark_used(requester: Requester, key: TemplateKey) -> None:
    """Remember that the requester used a template just now, which lifts it to the top of their lists."""
    if not isinstance(await _visible_info(requester, key), LibraryError):
        await user_state_repository.touch_used(requester.user_id, key.kind.value, key.id)


async def create_folder(requester: Requester, scope: TemplateScope, name: str, emoji: str) -> int | LibraryError:
    """Create a folder for the templates of `scope` and return its id."""
    user_id, guild_id = owner_ids(requester, scope)
    if not _may_edit(requester, user_id, guild_id):
        return LibraryError.NO_PERMISSION

    cleaned = clean_name(name, MAX_FOLDER_NAME_LENGTH)
    if cleaned is None:
        return LibraryError.FOLDER_NAME_INVALID
    if await folder_repository.count_folders(user_id, guild_id) >= MAX_FOLDERS_PER_OWNER:
        return LibraryError.FOLDER_LIMIT

    folder_id = await folder_repository.create_folder(user_id, guild_id, cleaned, emoji)
    return folder_id if folder_id is not None else LibraryError.FOLDER_NAME_TAKEN


async def _editable_folder(requester: Requester, folder_id: int) -> folder_repository.FolderRecord | LibraryError:
    """The folder - if it exists and the requester may see it and change it."""
    folder = await folder_repository.get_folder(folder_id)
    if folder is None or not _may_see(requester, folder.user_id, folder.guild_id):
        return LibraryError.FOLDER_NOT_FOUND
    return folder if _may_edit(requester, folder.user_id, folder.guild_id) else LibraryError.NO_PERMISSION


async def rename_folder(requester: Requester, folder_id: int, name: str, emoji: str) -> LibraryError | None:
    """Change the name and the emoji of a folder."""
    folder = await _editable_folder(requester, folder_id)
    if isinstance(folder, LibraryError):
        return folder
    cleaned = clean_name(name, MAX_FOLDER_NAME_LENGTH)
    if cleaned is None:
        return LibraryError.FOLDER_NAME_INVALID
    return None if await folder_repository.rename_folder(folder_id, cleaned, emoji) else LibraryError.FOLDER_NAME_TAKEN


async def delete_folder(requester: Requester, folder_id: int) -> LibraryError | None:
    """Delete a folder; its templates stay, unsorted."""
    folder = await _editable_folder(requester, folder_id)
    if isinstance(folder, LibraryError):
        return folder
    return None if await folder_repository.delete_folder(folder_id) else LibraryError.FOLDER_NOT_FOUND

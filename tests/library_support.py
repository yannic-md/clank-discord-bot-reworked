from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Member, Permissions, TextChannel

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
from core.db.repositories.template_library.folder_repository import FolderRecord
from core.db.repositories.template_library.owners import NO_GUILD, NO_USER
from core.db.repositories.template_library.template_repository import TemplateInfo
from core.db.repositories.template_library.usage_repository import UsageRecord
from core.db.repositories.template_library.user_state_repository import UserStateRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.library.core.models import TemplateCatalog, TemplateKey
from features.misc.builder.library.core.permissions import Requester
from features.misc.builder.library.operations.usage import Snapshot
from features.misc.builder.library.ui.template_screens import CatalogSession

GUILD = 1
USER = 2
OTHER_USER = 3
OTHER_GUILD = 9
SENT_MESSAGE_URL = "https://discord.com/channels/1/7/42"


def requester(*, user_id: int = USER, guild_id: int = GUILD, manages_server: bool = False) -> Requester:
    """Somebody who asks something of the library."""
    return Requester(user_id=user_id, guild_id=guild_id, manages_server=manages_server)


Written = Mapping[Any, Any]
"""An embed, a button or a component the way a test writes it down. The keys are `Any` on purpose: a type checker that reads
a literal on its own makes a `dict[Literal["kind"], ...]` of it, which no `dict[str, ...]` takes."""


class FakeUsageProvider:
    """A module that keeps snapshots of templates, as far as the library asks of it (`UsageProvider`): it knows every place
    and says `description` about it."""

    def __init__(self, module: str = "test", description: str | None = "A button") -> None:
        self.module = module
        self.description = description
        self.described: list[tuple[str, SupportedLanguage]] = []
        """The places the library asked about, and in which language."""
        self.refreshed: list[tuple[str, TemplateKey, Snapshot]] = []
        """The snapshots the library asked it to replace."""

    async def describe(self, reference: str, language: SupportedLanguage) -> str | None:
        self.described.append((reference, language))
        return self.description

    async def refresh(self, reference: str, key: TemplateKey, snapshot: Snapshot) -> bool:
        self.refreshed.append((reference, key, snapshot))
        return False


@dataclass
class FakeLibraryDb:
    """What the repositories of the library keep, in memory."""

    rows: dict[tuple[str, int], dict[str, Any]] = field(default_factory=dict)
    folders: dict[int, FolderRecord] = field(default_factory=dict)
    states: dict[tuple[int, str, int], UserStateRecord] = field(default_factory=dict)
    usages: list[UsageRecord] = field(default_factory=list)
    next_id: int = 100

    # ------------------------------------------------------------------ what a test sets up

    def add_embed(
        self,
        name: str = "Welcome",
        *,
        user_id: int = USER,
        guild_id: int = NO_GUILD,
        icon: str = "👋",
        content: str = "Hello",
        embeds: Sequence[Written] | None = None,
        rows: Sequence[Sequence[Written]] | None = None,
        folder_id: int | None = None,
    ) -> int:
        """Store an embed template and return its id."""
        return self._add(
            "embed",
            user_id,
            guild_id,
            name,
            icon,
            folder_id,
            content=content,
            embeds=[{"title": "x"}] if embeds is None else list(embeds),
            rows=[list(row) for row in rows or []],
        )

    def add_container(
        self,
        name: str = "Rules",
        *,
        user_id: int = USER,
        guild_id: int = NO_GUILD,
        icon: str = "📜",
        components: Sequence[Written] | None = None,
        folder_id: int | None = None,
    ) -> int:
        """Store a container template and return its id."""
        stored = [{"kind": "text_display", "content": "Be nice"}] if components is None else list(components)
        return self._add("container", user_id, guild_id, name, icon, folder_id, components=stored)

    def add_server_embed(self, name: str = "Server welcome", **fields: Any) -> int:
        """Store an embed template of the server."""
        return self.add_embed(name, user_id=NO_USER, guild_id=GUILD, **fields)

    def add_folder(self, name: str = "Welcome", *, user_id: int = USER, guild_id: int = NO_GUILD, emoji: str = "📁") -> int:
        """Store a folder and return its id."""
        folder_id = self._new_id()
        self.folders[folder_id] = FolderRecord(folder_id, user_id, guild_id, name, emoji)
        return folder_id

    def _new_id(self) -> int:
        self.next_id += 1
        return self.next_id

    def _add(
        self,
        kind: str,
        user_id: int,
        guild_id: int,
        name: str,
        icon: str,
        folder_id: int | None,
        **payload: Any,
    ) -> int:
        template_id = self._new_id()
        self.rows[(kind, template_id)] = {
            "id": template_id,
            "user_id": user_id,
            "guild_id": guild_id,
            "name": name,
            "icon": icon,
            "folder_id": folder_id,
            "created_at": datetime(2026, 1, 1),
            "updated_at": datetime(2026, 1, 1),
            **payload,
        }
        return template_id

    # ------------------------------------------------------------------ the repositories

    @staticmethod
    def _info(kind: str, row: dict[str, Any]) -> TemplateInfo:
        return TemplateInfo(
            kind, row["id"], row["user_id"], row["guild_id"], row["name"], row["icon"], row["folder_id"],
            row["created_at"], row["updated_at"],
        )  # fmt: skip

    async def list_infos(self, user_id: int, guild_id: int) -> list[TemplateInfo]:
        found = [
            self._info(kind, row)
            for (kind, _), row in self.rows.items()
            if (row["user_id"] == user_id and row["guild_id"] == NO_GUILD)
            or (guild_id != NO_GUILD and row["guild_id"] == guild_id)
        ]
        return sorted(found, key=lambda info: info.name)

    async def get_info(self, kind: str, template_id: int) -> TemplateInfo | None:
        row = self.rows.get((kind, template_id))
        return self._info(kind, row) if row is not None else None

    async def count_owned(self, user_id: int, guild_id: int) -> int:
        return sum(1 for row in self.rows.values() if (row["user_id"], row["guild_id"]) == (user_id, guild_id))

    async def rename_template(self, kind: str, template_id: int, name: str) -> bool:
        row = self.rows.get((kind, template_id))
        if row is None or any(
            other is not row
            and (other["user_id"], other["guild_id"]) == (row["user_id"], row["guild_id"])
            and other["name"].casefold() == name.casefold()
            for (other_kind, _), other in self.rows.items()
            if other_kind == kind
        ):
            return False
        row["name"] = name
        return True

    async def set_folder(self, kind: str, template_id: int, folder_id: int | None) -> bool:
        return self._change(kind, template_id, folder_id=folder_id)

    def _change(self, kind: str, template_id: int, **values: Any) -> bool:
        row = self.rows.get((kind, template_id))
        if row is None:
            return False
        row.update(values)
        return True

    async def delete_template(self, kind: str, template_id: int) -> bool:
        return self.rows.pop((kind, template_id), None) is not None

    async def get_embed(self, template_id: int) -> EmbedTemplateRecord | None:
        row = self.rows.get(("embed", template_id))
        if row is None:
            return None
        return EmbedTemplateRecord(
            row["id"], row["user_id"], row["guild_id"], row["name"], row["icon"], row["content"], row["embeds"], row["rows"]
        )

    async def get_container(self, template_id: int) -> ContainerTemplateRecord | None:
        row = self.rows.get(("container", template_id))
        if row is None:
            return None
        return ContainerTemplateRecord(
            row["id"], row["user_id"], row["guild_id"], row["name"], row["icon"], row["components"]
        )

    def _upsert(self, kind: str, user_id: int, guild_id: int, name: str, **fields: Any) -> int:
        for (existing_kind, template_id), row in self.rows.items():
            if (existing_kind, row["user_id"], row["guild_id"], row["name"].casefold()) == (
                kind,
                user_id,
                guild_id,
                name.casefold(),
            ):
                row.update(fields)
                return template_id
        return self._add(kind, user_id, guild_id, name, fields.pop("icon"), fields.pop("folder_id"), **fields)

    async def upsert_embed(
        self, user_id: int, guild_id: int, name: str, icon: str, content: str, embeds_data: Any, rows_data: Any,
        folder_id: int | None,
    ) -> int:  # fmt: skip
        return self._upsert(
            "embed", user_id, guild_id, name, icon=icon, content=content, embeds=embeds_data, rows=rows_data,
            folder_id=folder_id,
        )  # fmt: skip

    async def upsert_container(
        self, user_id: int, guild_id: int, name: str, icon: str, components_data: Any, folder_id: int | None
    ) -> int:
        return self._upsert("container", user_id, guild_id, name, icon=icon, components=components_data, folder_id=folder_id)

    async def list_folders(self, user_id: int, guild_id: int) -> list[FolderRecord]:
        found = [f for f in self.folders.values() if (f.user_id, f.guild_id) == (user_id, guild_id)]
        return sorted(found, key=lambda folder: folder.name)

    async def get_folder(self, folder_id: int) -> FolderRecord | None:
        return self.folders.get(folder_id)

    async def count_folders(self, user_id: int, guild_id: int) -> int:
        return len(await self.list_folders(user_id, guild_id))

    async def create_folder(self, user_id: int, guild_id: int, name: str, emoji: str) -> int | None:
        if any(f.name.casefold() == name.casefold() for f in await self.list_folders(user_id, guild_id)):
            return None
        return self.add_folder(name, user_id=user_id, guild_id=guild_id, emoji=emoji)

    async def rename_folder(self, folder_id: int, name: str, emoji: str) -> bool:
        folder = self.folders.get(folder_id)
        if folder is None or any(
            other.id != folder_id
            and (other.user_id, other.guild_id) == (folder.user_id, folder.guild_id)
            and other.name.casefold() == name.casefold()
            for other in self.folders.values()
        ):
            return False
        self.folders[folder_id] = FolderRecord(folder_id, folder.user_id, folder.guild_id, name, emoji)
        return True

    async def delete_folder(self, folder_id: int) -> bool:
        for row in self.rows.values():
            if row["folder_id"] == folder_id:
                row["folder_id"] = None
        return self.folders.pop(folder_id, None) is not None

    async def list_states(self, user_id: int) -> list[UserStateRecord]:
        return [state for (owner, _, _), state in self.states.items() if owner == user_id]

    async def set_favourite(self, user_id: int, kind: str, template_id: int, favourite: bool) -> None:
        old = self.states.get((user_id, kind, template_id))
        self.states[(user_id, kind, template_id)] = UserStateRecord(
            kind, template_id, favourite, old.last_used_at if old else None
        )

    async def touch_used(self, user_id: int, kind: str, template_id: int) -> None:
        old = self.states.get((user_id, kind, template_id))
        self.states[(user_id, kind, template_id)] = UserStateRecord(
            kind, template_id, old.favourite if old else False, datetime(2026, 6, 1)
        )

    async def delete_states_of_template(self, kind: str, template_id: int) -> None:
        for key in [key for key in self.states if key[1:] == (kind, template_id)]:
            del self.states[key]

    async def record_usage(self, kind: str, template_id: int, guild_id: int, module: str, reference: str) -> None:
        if not any(
            u.kind == kind and u.template_id == template_id and u.module == module and u.reference == reference
            for u in self.usages
        ):
            self.usages.append(UsageRecord(self._new_id(), kind, template_id, guild_id, module, reference))

    async def list_usages(self, kind: str, template_id: int) -> list[UsageRecord]:
        return [u for u in self.usages if (u.kind, u.template_id) == (kind, template_id)]

    async def delete_usage(self, usage_id: int) -> None:
        self.usages = [u for u in self.usages if u.id != usage_id]

    async def delete_usages_of_reference(self, module: str, reference: str) -> None:
        self.usages = [u for u in self.usages if (u.module, u.reference) != (module, reference)]

    async def delete_usages_of_template(self, kind: str, template_id: int) -> int:
        before = len(self.usages)
        self.usages = [u for u in self.usages if (u.kind, u.template_id) != (kind, template_id)]
        return before - len(self.usages)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> FakeLibraryDb:
        """Make the library use this instead of the database."""
        patches: list[tuple[Any, dict[str, Any]]] = [
            (template_repository, {
                "list_infos": self.list_infos, "get_info": self.get_info, "count_owned": self.count_owned,
                "rename_template": self.rename_template, "set_folder": self.set_folder,
                "delete_template": self.delete_template,
            }),
            (embed_repo, {"get_template": self.get_embed, "upsert_template": self.upsert_embed}),
            (container_repo, {"get_template": self.get_container, "upsert_template": self.upsert_container}),
            (folder_repository, {
                "list_folders": self.list_folders, "get_folder": self.get_folder, "count_folders": self.count_folders,
                "create_folder": self.create_folder, "rename_folder": self.rename_folder,
                "delete_folder": self.delete_folder,
            }),
            (user_state_repository, {
                "list_states": self.list_states, "set_favourite": self.set_favourite, "touch_used": self.touch_used,
                "delete_states_of_template": self.delete_states_of_template,
            }),
            (usage_repository, {
                "record_usage": self.record_usage, "list_usages": self.list_usages, "delete_usage": self.delete_usage,
                "delete_usages_of_reference": self.delete_usages_of_reference,
                "delete_usages_of_template": self.delete_usages_of_template,
            }),
        ]  # fmt: skip
        for module, functions in patches:
            for name, function in functions.items():
                monkeypatch.setattr(module, name, function)
        return self


@pytest.fixture
def library_db(monkeypatch: pytest.MonkeyPatch) -> FakeLibraryDb:
    """The template library, kept in memory."""
    return FakeLibraryDb().install(monkeypatch)


def catalog_of(session: CatalogSession) -> TemplateCatalog:
    """The templates the session has loaded."""
    assert session.catalog is not None
    return session.catalog


def fake_guild(guild_id: int = GUILD, **fields: Any) -> Any:
    """The parts of a server the library looks at. It stands in for a `Guild` - which a `SimpleNamespace` is not for a type
    checker - so it is typed as what it can be used as: anything."""
    return SimpleNamespace(id=guild_id, **fields)


def fake_member(user_id: int = USER, *, manage_guild: bool = False, guild_id: int = GUILD) -> SimpleNamespace:
    """The parts of a member the library looks at."""
    return SimpleNamespace(
        id=user_id, guild=fake_guild(guild_id), guild_permissions=SimpleNamespace(manage_guild=manage_guild)
    )


def fake_channel() -> MagicMock:
    """A text channel of the server the member may write in."""
    channel = MagicMock(spec=TextChannel)
    channel.id, channel.mention, channel.name = 7, "<#7>", "general"
    channel.send = AsyncMock(return_value=SimpleNamespace(jump_url=SENT_MESSAGE_URL))
    channel.guild = fake_guild(me=SimpleNamespace(display_name="Clank"), name="Clank HQ", member_count=3, members=[])
    channel.permissions_for = lambda member: Permissions(
        view_channel=True, send_messages=True, manage_webhooks=True, mention_everyone=True
    )
    return channel


def fake_interaction(*, manage_guild: bool = False, channel: MagicMock | None = None) -> MagicMock:
    """The interaction of a member (called Yannic) of the server, who may or may not manage it."""
    from tests.interactive.fakes import sample_author

    member = MagicMock(spec=Member)
    author = sample_author()
    member.id, member.mention, member.name, member.display_name = USER, author.mention, author.name, author.display_name
    member.created_at, member.joined_at = author.created_at, author.joined_at
    member.guild = fake_guild()
    member.guild_permissions = Permissions(manage_guild=manage_guild)

    interaction = MagicMock()
    interaction.user, interaction.guild_id = member, GUILD
    interaction.guild = fake_guild(name="Clank HQ", member_count=3, emojis=[])
    interaction.channel = channel or fake_channel()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction

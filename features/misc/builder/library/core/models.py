from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from features.misc.builder.interactive.models import PayloadKind

TEMPLATE_KINDS: tuple[PayloadKind, ...] = (PayloadKind.EMBED, PayloadKind.CONTAINER)
"""The kinds of template the library holds (a text is no template)."""

_KIND_PREFIXES: dict[PayloadKind, str] = {PayloadKind.EMBED: "e", PayloadKind.CONTAINER: "c"}


class TemplateScope(StrEnum):
    """Whose a template is: one user's own, or the server's - which everybody who may use the library can use."""

    PERSONAL = "personal"
    SERVER = "server"


class LibraryError(StrEnum):
    """Why something in the library was refused. The values double as the locale keys of the text that says so."""

    NOT_FOUND = "not_found"
    NO_PERMISSION = "no_permission"
    NAME_INVALID = "name_invalid"
    NAME_TAKEN = "name_taken"
    LIMIT_REACHED = "limit_reached"
    FOLDER_NOT_FOUND = "folder_not_found"
    FOLDER_NAME_INVALID = "folder_name_invalid"
    FOLDER_NAME_TAKEN = "folder_name_taken"
    FOLDER_LIMIT = "folder_limit"
    IMPORT_TOO_LARGE = "import_too_large"
    IMPORT_INVALID = "import_invalid"
    IMPORT_EMPTY = "import_empty"
    NOTHING_TO_SAVE = "nothing_to_save"
    TEMPLATE_EMPTY = "template_empty"
    AMBIGUOUS = "ambiguous"
    SERVER_ONLY = "server_only"


@dataclass(frozen=True, slots=True)
class TemplateKey:
    """Which template: its kind and its id. The two kinds are stored apart, so an id alone does not tell them."""

    kind: PayloadKind
    id: int

    def encode(self) -> str:
        """The key as a short text (`e:12`, `c:7`) - for the value of a dropdown option or a command parameter."""
        return f"{_KIND_PREFIXES[self.kind]}:{self.id}"

    @classmethod
    def decode(cls, value: str) -> TemplateKey | None:
        """The key a text stands for, or `None` if it is none."""
        prefix, _, number = value.partition(":")
        for kind, known in _KIND_PREFIXES.items():
            if prefix == known and number.isascii() and number.isdecimal():
                return cls(kind, int(number))
        return None


@dataclass(frozen=True, slots=True)
class LibraryEntry:
    """A template as the library lists it: without its payload, but with everything to order, filter and show it."""

    key: TemplateKey
    name: str
    icon: str
    scope: TemplateScope
    folder_id: int | None
    favourite: bool = False
    last_used_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def kind(self) -> PayloadKind:
        """Whether this is an embed or a container template."""
        return self.key.kind


@dataclass(frozen=True, slots=True)
class Folder:
    """A folder of the library; it belongs to the user or to the server."""

    id: int
    name: str
    emoji: str
    scope: TemplateScope


@dataclass(slots=True)
class TemplateCatalog:
    """Everything the screens know about the templates somebody can use: their own and those of the server."""

    user_id: int
    guild_id: int
    entries: list[LibraryEntry] = field(default_factory=list)
    folders: list[Folder] = field(default_factory=list)

    def entry(self, key: TemplateKey | None) -> LibraryEntry | None:
        """The entry with this key, or `None`."""
        if key is None:
            return None
        return next((entry for entry in self.entries if entry.key == key), None)

    def folder(self, folder_id: int | None) -> Folder | None:
        """The folder with this id, or `None`."""
        if folder_id is None:
            return None
        return next((folder for folder in self.folders if folder.id == folder_id), None)

    def only(self, scope: TemplateScope) -> TemplateCatalog:
        """The catalog with the templates and folders of one owner only - what a module that cannot take the others sees."""
        return TemplateCatalog(
            user_id=self.user_id,
            guild_id=self.guild_id,
            entries=[entry for entry in self.entries if entry.scope is scope],
            folders=self.folders_of(scope),
        )

    def folders_of(self, scope: TemplateScope) -> list[Folder]:
        """The folders of one owner."""
        return [folder for folder in self.folders if folder.scope is scope]

    @property
    def has_server_templates(self) -> bool:
        """Whether the server has any template."""
        return any(entry.scope is TemplateScope.SERVER for entry in self.entries)

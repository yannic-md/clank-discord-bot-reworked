import math
from collections.abc import Sequence
from dataclasses import dataclass

from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.models import LibraryEntry, TemplateScope

ALL: str = "all"
FAVOURITES: str = "favourites"
PERSONAL: str = "personal"
SERVER: str = "server"
ALPHABETICAL: str = "alphabetical"
CREATED: str = "created"
"""The built-in views of the folder dropdown: every template, the favourites, the templates of the user, those of the
server, every template from A to Z and every template by the day it was made (the newest first). The folders of the
owners are the other entries."""

_SCOPE_VIEWS: dict[str, TemplateScope] = {PERSONAL: TemplateScope.PERSONAL, SERVER: TemplateScope.SERVER}
"""The views that show the templates of one owner only."""


@dataclass(frozen=True, slots=True)
class LibraryFilter:
    """What the templates of a list have to be: of one kind, in one folder (or view), matching a text."""

    kind: PayloadKind | None = None
    folder: str | int = ALL
    """One of the built-in views (`ALL`, `FAVOURITES`, `PERSONAL`, `SERVER`, `ALPHABETICAL`, `CREATED`) - or the id of a
    folder."""
    query: str = ""


def matches(entry: LibraryEntry, library_filter: LibraryFilter) -> bool:
    """Whether the entry passes the filter."""
    if library_filter.kind is not None and entry.kind is not library_filter.kind:
        return False

    folder = library_filter.folder
    if folder == FAVOURITES and not entry.favourite:
        return False
    if isinstance(folder, str) and folder in _SCOPE_VIEWS and entry.scope is not _SCOPE_VIEWS[folder]:
        return False
    if isinstance(folder, int) and entry.folder_id != folder:
        return False

    query = library_filter.query.strip().casefold()
    return not query or query in entry.name.casefold()


def _by_name(entry: LibraryEntry) -> str:
    """The name the way templates are put in order: without regard to case."""
    return entry.name.casefold()


def _by_use(entry: LibraryEntry) -> tuple[float, str]:
    """The ones used last first (those never used come after them) - and by name where that is equal. A favourite is no
    reason to put a template first: the favourites have a view of their own."""
    used = entry.last_used_at
    return -used.timestamp() if used is not None else math.inf, _by_name(entry)


def _by_age(entry: LibraryEntry) -> tuple[float, str]:
    """The newest first (a template without a date comes last) - and by name where that is equal."""
    created = entry.created_at
    return -created.timestamp() if created is not None else math.inf, _by_name(entry)


def select_entries(entries: Sequence[LibraryEntry], library_filter: LibraryFilter) -> list[LibraryEntry]:
    """The entries that pass the filter, in the order the picker shows them. That depends on the view: from A to Z, the
    newest first, or - everywhere else - the ones used most recently first. The name always decides where the rest is
    equal: it is the secondary order of every view."""
    found = [entry for entry in entries if matches(entry, library_filter)]
    if library_filter.folder == ALPHABETICAL:
        return sorted(found, key=_by_name)
    if library_filter.folder == CREATED:
        return sorted(found, key=_by_age)
    return sorted(found, key=_by_use)

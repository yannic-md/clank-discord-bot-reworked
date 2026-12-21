from dataclasses import dataclass
from typing import Protocol

from discord import Interaction, Member

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateCatalog
from features.misc.builder.library.core.permissions import Requester, can_edit_server_library
from features.misc.builder.library.operations import transfer, usage
from features.misc.builder.library.ui.state import PickerState

MAX_LISTED_USAGES: int = 5
"""How many of the places that use a template the warning before deleting it names."""


class CatalogSession(Protocol):
    """The part of a builder session (`BuilderSession`, `ContainerBuilderSession`) that tells who the author is and holds
    the templates they can use."""

    language: SupportedLanguage
    guild_id: int
    slashcmd_author_id: int
    slashcmd_author: Member
    catalog: TemplateCatalog | None
    """The templates the author can use, loaded when a screen that offers them opens and whenever it changes them."""


class TemplateSession(CatalogSession, Protocol):
    """The part of a builder session the template screen works with."""

    picker: PickerState
    active_template: LibraryEntry | None
    """The template that was loaded into the builder last (or saved from it): saving again replaces it."""


def requester_of(session: CatalogSession) -> Requester:
    """The author of the builder session as the library sees them."""
    return Requester(session.slashcmd_author_id, session.guild_id, can_edit_server_library(session.slashcmd_author))


async def load_catalog(session: CatalogSession) -> TemplateCatalog:
    """Load the templates the author can use (again) into the session."""
    catalog = await service.load_catalog(requester_of(session))
    session.catalog = catalog
    return catalog


async def reload_catalog(session: TemplateSession) -> TemplateCatalog:
    """Load the templates the author can use again - and drop what is chosen if it is gone."""
    catalog = await load_catalog(session)
    if catalog.entry(session.picker.selected) is None:
        session.picker.selected = None
    if session.active_template is not None:
        session.active_template = catalog.entry(session.active_template.key)
    return catalog


def current_catalog(session: CatalogSession) -> TemplateCatalog:
    """The catalog the screen shows: the one that was loaded - or an empty one, as the library cannot be reached."""
    return session.catalog or TemplateCatalog(user_id=session.slashcmd_author_id, guild_id=session.guild_id)


@dataclass(frozen=True, slots=True)
class DeleteOutcome:
    """What pressing "delete" on a template screen came to: nothing at all (`error` says why), a warning that has to be
    confirmed first, or the template is gone."""

    error: str | None = None
    warning: str | None = None
    deleted: bool = False


async def toggle_favourite(session: TemplateSession) -> str | None:
    """Make the chosen template a favourite - or not, if it is one already. The text of the problem, if there is one."""
    language = session.language
    entry = current_catalog(session).entry(session.picker.selected)
    if entry is None:
        return translate(language, "builder.errors.no_template_selected")

    problem = await service.set_favourite(requester_of(session), entry.key, not entry.favourite)
    await reload_catalog(session)
    return error_text(language, problem) if problem is not None else None


async def export_chosen(interaction: Interaction, session: TemplateSession) -> str | None:
    """Send the chosen template as a file, in a message only the person sees. The text of the problem, if there is one -
    nothing was sent then, and the interaction is still to be answered."""
    language = session.language
    entry = current_catalog(session).entry(session.picker.selected)
    if entry is None:
        return translate(language, "builder.errors.no_template_selected")

    problem = await transfer.send_export(interaction, language, requester_of(session), entry)
    if problem is None:
        return None
    await reload_catalog(session)  # it is gone, or no longer the person's
    return error_text(language, problem)


async def delete_chosen(session: TemplateSession) -> DeleteOutcome:
    """Delete the chosen template. One that places still use is only deleted once the warning that names them was
    shown and the button was pressed again (the picker remembers that in `pending_delete`)."""
    language = session.language
    picker = session.picker
    entry = current_catalog(session).entry(picker.selected)
    if entry is None:
        return DeleteOutcome(error=translate(language, "builder.errors.no_template_selected"))

    places = await usage.usages_of(entry.key, language)
    if places and picker.pending_delete != entry.key:
        picker.pending_delete = entry.key
        return DeleteOutcome(warning=usage_warning(language, entry, places))

    picker.pending_delete = None
    problem = await service.delete_template(requester_of(session), entry.key)
    await reload_catalog(session)
    if problem is not None and problem is not LibraryError.NOT_FOUND:
        return DeleteOutcome(error=error_text(language, problem))
    return DeleteOutcome(deleted=True)


def usage_warning(language: SupportedLanguage, entry: LibraryEntry, places: list[usage.Usage]) -> str:
    """The warning that a template is still used, naming some of the places - sent before it is deleted."""
    listed = "\n".join(f"> {place.description}" for place in places[:MAX_LISTED_USAGES])
    more = (
        f"\n> {lt(language, 'usage.more', count=len(places) - MAX_LISTED_USAGES)}" if len(places) > MAX_LISTED_USAGES else ""
    )
    return lt(language, "usage.delete_warning", count=len(places), name=entry.name) + f"\n{listed}{more}"

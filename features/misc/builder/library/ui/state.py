from collections.abc import Sequence
from dataclasses import dataclass

from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import filters
from features.misc.builder.library.core.filters import LibraryFilter
from features.misc.builder.library.core.models import TemplateKey


@dataclass(slots=True)
class PickerState:
    """What a picker has been told so far - the filters and the page, and the template that is chosen. It lives as long as
    the screen that owns the picker does, so the picker looks the same after any click."""

    kind: PayloadKind | None = None
    """Which kind of template is listed, where the screen offers more than one (`None`: all of them)."""
    folder: str | int = filters.ALL
    """The folder - or built-in view, like the templates of the server only - the list is narrowed down to."""
    query: str = ""
    page: int = 0
    selected: TemplateKey | None = None
    pending_delete: TemplateKey | None = None
    """The template whose deletion was asked for while places still use it: the next press of "delete" does it."""

    def filter(self, kinds: Sequence[PayloadKind]) -> LibraryFilter:
        """The filter the state stands for; a screen that offers one kind of template only lists that."""
        kind = kinds[0] if len(kinds) == 1 else self.kind
        return LibraryFilter(kind, self.folder, self.query)

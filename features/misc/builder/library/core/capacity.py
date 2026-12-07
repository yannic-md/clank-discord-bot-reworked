from dataclasses import dataclass

from core.enums.language import SupportedLanguage
from features.misc.builder.library.core import service
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import TemplateCatalog, TemplateScope

WARNING_PERCENT: int = 80
"""From how many percent of the places on, a warning says that they are running out."""


@dataclass(frozen=True, slots=True)
class Capacity:
    """The places for the templates of one owner."""

    scope: TemplateScope
    used: int
    limit: int

    @property
    def is_full(self) -> bool:
        """Whether no further template fits."""
        return self.used >= self.limit

    @property
    def is_running_out(self) -> bool:
        """Whether the places are used up to the point the warning is for - but not so far that they are all gone."""
        return not self.is_full and self.used * 100 >= self.limit * WARNING_PERCENT


def capacities(catalog: TemplateCatalog) -> list[Capacity]:
    """The places of the user, then those of the server, with what the catalog holds of each."""
    return [
        Capacity(scope, sum(1 for entry in catalog.entries if entry.scope is scope), service.limit_for(scope))
        for scope in (TemplateScope.PERSONAL, TemplateScope.SERVER)
    ]


def capacity_text(language: SupportedLanguage, catalog: TemplateCatalog) -> str:
    """For each owner the line that tells how many places are used - and, right under it, the warning if their places run low
    or out."""
    lines: list[str] = []
    for place in capacities(catalog):
        scope = place.scope.value
        lines.append(lt(language, f"screen.capacity.{scope}", used=place.used, limit=place.limit))
        if place.is_full:
            lines.append(lt(language, f"screen.capacity.full.{scope}"))
        elif place.is_running_out:
            lines.append(lt(language, f"screen.capacity.almost.{scope}", used=place.used, limit=place.limit))
    return "\n".join(lines)

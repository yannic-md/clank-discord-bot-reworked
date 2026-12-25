import json
from dataclasses import dataclass
from typing import Any

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.models import PayloadKind

DESIGN_OF_KIND: dict[PayloadKind, MessageDesign] = {
    PayloadKind.CONTAINER: MessageDesign.CUSTOM_CONTAINER,
    PayloadKind.EMBED: MessageDesign.CUSTOM_EMBED,
}


@dataclass(frozen=True, slots=True)
class CustomTemplate:
    """The template a server built for its own design: a copy of what the builder handed over, so it does not change (or go)
    with the templates of the library.

    It is kept as text, so that it can tell messages of different templates apart (two servers with the same template get the
    same message) and every message starts with a copy of its own.
    """

    kind: PayloadKind
    """`CONTAINER` (the container builder) or `EMBED` (the embed builder)."""
    source: str
    """The message and its components or embeds, as JSON."""

    @classmethod
    def of(cls, kind: PayloadKind, content: str, data: list[dict[str, object]]) -> CustomTemplate:
        """A template of what a builder handed over."""
        return cls(kind, json.dumps({"content": content, "data": data}, ensure_ascii=False, sort_keys=True))

    @classmethod
    def from_data(cls, stored: object) -> CustomTemplate | None:
        """The template of its stored form, or `None` if that is not one (a hand-edited or older row)."""
        if not isinstance(stored, dict):
            return None

        kind, content, data = stored.get("kind"), stored.get("content"), stored.get("data")
        if kind not in (PayloadKind.CONTAINER.value, PayloadKind.EMBED.value) or not isinstance(data, list):
            return None
        return cls.of(PayloadKind(kind), content if isinstance(content, str) else "", data)

    def to_data(self) -> dict[str, Any]:
        """The form that is stored."""
        return {"kind": self.kind.value, **json.loads(self.source)}

    @property
    def design(self) -> MessageDesign:
        """The design a message of this template is."""
        return DESIGN_OF_KIND[self.kind]

    @property
    def content(self) -> str:
        """The text of the message above its embeds (a container has none)."""
        return str(json.loads(self.source)["content"])

    @property
    def data(self) -> list[dict[str, object]]:
        """The components or embeds, a new copy every time."""
        data: list[dict[str, object]] = json.loads(self.source)["data"]
        return data


def templates_from_data(stored: object) -> dict[SupportedLanguage, CustomTemplate]:
    """The templates of a server in their stored form: one for every language that has one."""
    if not isinstance(stored, dict):
        return {}

    templates: dict[SupportedLanguage, CustomTemplate] = {}
    for language in SupportedLanguage:
        found: CustomTemplate | None = CustomTemplate.from_data(stored.get(language.value))
        if found is not None:
            templates[language] = found
    return templates

from collections.abc import Callable

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.classic import render_classic, render_classic_compact
from features.global_chat.designs.container import render_container, render_container_compact
from features.global_chat.designs.custom.renderer import render_custom
from features.global_chat.designs.plain import render_plain
from features.global_chat.message_flow.model import ChatMessage

DEFAULT_DESIGN: MessageDesign = MessageDesign.CONTAINER
"""The design of a server that has not chosen one (and of the copy sent by direct message)."""

DESIGNS: dict[MessageDesign, Callable[[ChatMessage, SupportedLanguage], OutgoingMessage]] = {
    MessageDesign.CONTAINER: render_container,
    MessageDesign.CONTAINER_COMPACT: render_container_compact,
    MessageDesign.CLASSIC: render_classic,
    MessageDesign.CLASSIC_COMPACT: render_classic_compact,
    MessageDesign.PLAIN: render_plain,
}

COMPONENT_DESIGNS: dict[MessageDesign, Callable[..., OutgoingMessage]] = {
    MessageDesign.CONTAINER: render_container,
    MessageDesign.CONTAINER_COMPACT: render_container_compact,
}
"""The designs made of components: they can carry a `heading` above their container."""


CUSTOM_DESIGNS: frozenset[MessageDesign] = frozenset({MessageDesign.CUSTOM_CONTAINER, MessageDesign.CUSTOM_EMBED})
"""The designs a server builds itself: they need its template."""


def render_message(
    design: MessageDesign,
    message: ChatMessage,
    language: SupportedLanguage,
    template: CustomTemplate | None = None,
    *,
    fallback: MessageDesign = DEFAULT_DESIGN,
) -> OutgoingMessage:
    """The message as the servers with this design and language are sent it. `template` is that of a custom design; if the
    message cannot be shown in it (there is none for this design, or it breaks on it), `fallback` is used."""
    if design not in CUSTOM_DESIGNS:
        return DESIGNS[design](message, language)

    shown: OutgoingMessage | None = None
    if template is not None and template.design is design:
        shown = render_custom(message, language, template)
    return shown if shown is not None else DESIGNS[fallback](message, language)

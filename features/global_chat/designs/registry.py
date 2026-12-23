from collections.abc import Callable

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.classic import render_classic, render_classic_compact
from features.global_chat.designs.container import render_container, render_container_compact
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


def render_message(design: MessageDesign, message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The message as the servers with this design and language are sent it."""
    return DESIGNS[design](message, language)

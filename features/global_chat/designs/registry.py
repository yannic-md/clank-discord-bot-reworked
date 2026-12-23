from collections.abc import Callable

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.classic import render_classic
from features.global_chat.designs.container import render_container
from features.global_chat.message_flow.model import ChatMessage

DEFAULT_DESIGN: MessageDesign = MessageDesign.CONTAINER
"""The design of a server that has not chosen one (and of the copy sent by direct message)."""

DESIGNS: dict[MessageDesign, Callable[[ChatMessage, SupportedLanguage], OutgoingMessage]] = {
    MessageDesign.CONTAINER: render_container,
    MessageDesign.CLASSIC: render_classic,
}


def render_message(design: MessageDesign, message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    """The message as the servers with this design and language are sent it."""
    return DESIGNS[design](message, language)

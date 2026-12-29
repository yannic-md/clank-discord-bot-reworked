from collections.abc import Callable

import pytest
from discord.ui import TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.classic import render_classic, render_classic_compact
from features.global_chat.designs.container import render_container, render_container_compact
from features.global_chat.designs.custom import compose_custom
from features.global_chat.designs.custom_example import example_template
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.design_support import chat_message


def _custom(message: ChatMessage, language: SupportedLanguage) -> OutgoingMessage:
    return compose_custom(message, language, example_template(PayloadKind.CONTAINER, language))


def _shown(message: OutgoingMessage) -> str:
    """Everything a sent message says about its author."""
    texts: list[str] = [str(embed.author.name) for embed in message.embeds if embed.author.name]
    if message.view is not None:
        for item in message.view.walk_children():
            if isinstance(item, TextDisplay):
                texts.append(item.content)
    return "\n".join(texts)


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("level_up", [True, False])
@pytest.mark.parametrize(
    "render", [render_container, render_container_compact, render_classic, render_classic_compact, _custom]
)
def test_the_message_that_reaches_a_level_says_so_beside_it(
    render: Callable[[ChatMessage, SupportedLanguage], OutgoingMessage], level_up: bool, language: SupportedLanguage
) -> None:
    author = ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01", level=10, level_up=level_up)
    note: str = translate(language, "global_chat.message.level_up", line="Level - 10")

    shown: str = _shown(render(chat_message(author=author), language))

    assert (note in shown) is level_up
    assert "Level - 10" in shown

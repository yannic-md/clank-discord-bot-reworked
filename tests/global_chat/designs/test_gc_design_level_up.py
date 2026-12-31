from collections.abc import Callable

import pytest
from discord.ui import TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import RANK_NAME_LEVEL
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.classic import render_classic, render_classic_compact
from features.global_chat.designs.container import render_container, render_container_compact
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.renderer import compose_custom
from features.global_chat.levels.ranks import rank_of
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
@pytest.mark.parametrize(("level", "key"), [(11, "level_up"), (10, "rank_up")])  # (a rank begins at level 10)
@pytest.mark.parametrize(
    "render", [render_container, render_container_compact, render_classic, render_classic_compact, _custom]
)
def test_the_message_that_reaches_a_level_says_so_beside_it(
    render: Callable[[ChatMessage, SupportedLanguage], OutgoingMessage],
    level: int,
    key: str,
    level_up: bool,
    language: SupportedLanguage,
) -> None:
    author = ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01", level=level, level_up=level_up)
    note: str = translate(language, f"global_chat.message.{key}", line=f"Level - {level}")

    shown: str = _shown(render(chat_message(author=author), language))

    assert (note in shown) is level_up
    assert f"Level - {level}" in shown


@pytest.mark.parametrize("render", [render_container, render_classic, _custom])
@pytest.mark.parametrize(("level", "named"), [(RANK_NAME_LEVEL + 3, True), (RANK_NAME_LEVEL - 1, False)])
def test_a_legend_is_shown_with_the_name_they_gave_their_rank(
    render: Callable[[ChatMessage, SupportedLanguage], OutgoingMessage], level: int, named: bool
) -> None:
    author = ChatAuthor(5, "Alice", None, "alice_01", level=level, rank_name="Kaffeekönig")

    shown = _shown(render(chat_message(author=author), SupportedLanguage.GERMAN))

    assert ("Kaffeekönig" in shown) is named
    assert (rank_of(level).title(SupportedLanguage.GERMAN) in shown) is not named

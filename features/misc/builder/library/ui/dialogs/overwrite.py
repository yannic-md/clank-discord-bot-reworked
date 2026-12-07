import contextlib

from discord import ButtonStyle, Colour, HTTPException, Interaction, Message, NotFound
from discord.ui import ActionRow, Button, Container, Item, LayoutView, TextDisplay

from core.enums.language import SupportedLanguage
from core.setup.errors import error_handler
from features.misc.builder.interactive.editor.screens.controls import Callback, button
from features.misc.builder.interactive.editor.screens.spec import Control
from features.misc.builder.library.core.messages import lt
from features.misc.builder.session import BUILDER_VIEW_TIMEOUT


def question_title(language: SupportedLanguage) -> str:
    """What the question is about, in a few words."""
    return lt(language, "overwrite.title")


def question_text(language: SupportedLanguage, name: str) -> str:
    """What replacing the template `name` means."""
    return lt(language, "overwrite.ask", name=name)


def question_controls(language: SupportedLanguage, on_confirm: Callback, on_cancel: Callback) -> list[Control]:
    """The buttons that answer the question: replace the template - or leave it as it is."""
    return [
        button(
            "overwrite_confirm",
            on_confirm,
            label=lt(language, "overwrite.confirm"),
            style=ButtonStyle.red,
            emoji="♻️",
        ),
        button(
            "overwrite_cancel",
            on_cancel,
            label=lt(language, "overwrite.cancel"),
            style=ButtonStyle.gray,
            emoji="↩️",
        ),
    ]


class OverwriteView(LayoutView):
    """The question as a message of its own - for the template screen. `on_confirm` replaces the template, `on_cancel`
    leaves it as it is."""

    message: Message | None = None

    def __init__(self, language: SupportedLanguage, name: str, *, on_confirm: Callback, on_cancel: Callback) -> None:
        """Ask whether the template `name` is to be replaced."""
        super().__init__(timeout=BUILDER_VIEW_TIMEOUT)
        text = f"### {question_title(language)}\n{question_text(language, name)}"
        self.add_item(Container(TextDisplay(text), accent_colour=Colour.orange()))
        self.add_item(ActionRow(*(control.item for control in question_controls(language, on_confirm, on_cancel))))

    async def on_timeout(self) -> None:
        """Disable the buttons of the sent message once the question expires."""
        if self.message is None:
            return

        for child in self.walk_children():
            if isinstance(child, Button):
                child.disabled = True
        with contextlib.suppress(HTTPException, NotFound):
            await self.message.edit(view=self)

    async def on_error(self, interaction: Interaction, error: Exception, item: Item) -> None:
        """Forward unhandled errors to the central error handler."""
        await error_handler(interaction, error)  # type: ignore[arg-type]

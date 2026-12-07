from discord import Colour
from discord.ui import ActionRow, Container, TextDisplay

from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views.base import BuilderLayoutView
from features.misc.builder.interactive.editor.screens.controls import Callback
from features.misc.builder.library.ui.dialogs.overwrite import question_controls, question_text, question_title


class OverwriteView(BuilderLayoutView):
    """The question whether a template that exists already is to be replaced by the one that is being saved. `on_confirm`
    replaces it, `on_cancel` leaves it as it is."""

    def __init__(self, session: ContainerBuilderSession, name: str, *, on_confirm: Callback, on_cancel: Callback) -> None:
        """Ask whether the template `name` is to be replaced."""
        super().__init__()
        self.session = session
        language = session.language

        text = f"### {question_title(language)}\n{question_text(language, name)}"
        self.add_item(Container(TextDisplay(text), accent_colour=Colour.orange()))
        self.add_item(ActionRow(*(control.item for control in question_controls(language, on_confirm, on_cancel))))

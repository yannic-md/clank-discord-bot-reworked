from discord import Colour, Embed
from discord.ui import Button

from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views.base import BuilderScreenView
from features.misc.builder.interactive.editor.screens.controls import Callback
from features.misc.builder.library.ui.dialogs.overwrite import question_controls, question_text, question_title

_PREFIX: str = "embed:overwrite"
"""Every button of the screen carries this prefix in its `custom_id`, so that a click after a restart leaves the preview
alone (see the dead-interaction handling)."""


class OverwriteView(BuilderScreenView):
    """The question whether a template that exists already is to be replaced by the one that is being saved. `on_confirm`
    replaces it, `on_cancel` leaves it as it is."""

    def __init__(self, session: BuilderSession, name: str, *, on_confirm: Callback, on_cancel: Callback) -> None:
        """Ask whether the template `name` is to be replaced."""
        super().__init__()
        self.session: BuilderSession = session
        language = session.language

        self.embeds = [
            Embed(title=question_title(language), description=question_text(language, name), colour=Colour.orange())
        ]
        for control in question_controls(language, on_confirm, on_cancel):
            if isinstance(control.item, Button):
                control.item.custom_id = f"{_PREFIX}:{control.name}"
            self.add_item(control.item)

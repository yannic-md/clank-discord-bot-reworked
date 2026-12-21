import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from logging import Logger

from discord import ButtonStyle, HTTPException, Interaction, NotFound
from discord.ui import Button, View

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.channel.closure import code_span, when_text
from features.global_chat.config import CLOSURE_CONFIRM_TIMEOUT_SECONDS

logger: Logger = logging.getLogger("discord")


def overwrite_text(language: SupportedLanguage, *, until: datetime | None, reason: str | None) -> str:
    """What an admin is asked before a lock that exists is replaced: one sentence that has in it what the admin entered -
    the reason and when the chat opens, or just the one of them that was given."""
    key: str = "global_chat.setup.closure.confirm"
    reason_part: str = translate(language, f"{key}.reason", reason=code_span(reason)) if reason is not None else ""
    time_part: str = translate(language, f"{key}.time", when=when_text(until)) if until is not None else ""
    if reason_part and time_part:
        what: str = translate(language, f"{key}.both", reason=reason_part, time=time_part)
    else:
        what = reason_part or time_part
    return translate(language, f"{key}.text", what=what)


class OverwriteView(View):
    """The two buttons under the question whether a lock is to be overwritten. "Overwrite" does what the admin asked for
    (`overwrite` does it and says what became of it), "Cancel" leaves the lock as it is. Only the admin who asked sees them
    (the question is private); after `CLOSURE_CONFIRM_TIMEOUT_SECONDS` they go away."""

    def __init__(
        self, interaction: Interaction, language: SupportedLanguage, overwrite: Callable[[], Awaitable[str]]
    ) -> None:
        """`interaction` is the command the question answers; the buttons speak `language`."""
        super().__init__(timeout=CLOSURE_CONFIRM_TIMEOUT_SECONDS)
        self._interaction: Interaction = interaction
        self._language: SupportedLanguage = language
        self._overwrite: Callable[[], Awaitable[str]] = overwrite
        self._used: bool = False

        confirm: Button = Button(
            label=translate(language, "global_chat.setup.closure.confirm.overwrite"), style=ButtonStyle.danger, emoji="🔄"
        )
        confirm.callback = self._on_overwrite  # type: ignore[method-assign]
        cancel: Button = Button(
            label=translate(language, "global_chat.setup.closure.confirm.cancel"), style=ButtonStyle.secondary
        )
        cancel.callback = self._on_cancel  # type: ignore[method-assign]
        self.add_item(confirm)
        self.add_item(cancel)

    async def _on_overwrite(self, interaction: Interaction) -> None:
        """Replace the lock, and show what became of it in the place of the question."""
        if self._used:  # (pressed twice)
            await interaction.response.defer()
            return

        self._used = True
        self.stop()
        await interaction.response.defer()
        text: str = await self._overwrite()
        await interaction.edit_original_response(content=text, view=None)

    async def _on_cancel(self, interaction: Interaction) -> None:
        """Leave the lock as it is."""
        if self._used:
            await interaction.response.defer()
            return

        self._used = True
        self.stop()
        await interaction.response.edit_message(
            content=translate(self._language, "global_chat.setup.closure.confirm.cancelled"), view=None
        )

    async def on_timeout(self) -> None:
        """Take the buttons away: nobody answered."""
        if self._used:
            return

        try:
            await self._interaction.edit_original_response(view=None)
        except NotFound, HTTPException:
            logger.info("Could not take the buttons from the question about overwriting a lock")

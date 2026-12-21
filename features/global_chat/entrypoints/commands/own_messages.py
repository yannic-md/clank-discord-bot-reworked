from typing import Any

from discord import Interaction, TextStyle
from discord.ui import Modal, TextInput

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageStatus
from core.enums.language import SupportedLanguage
from core.i18n.discord_translator import cmd
from core.i18n.resolve import get_language
from core.i18n.translator import translate
from features.global_chat.common.ids import utc_now
from features.global_chat.config import EDIT_WINDOW_SECONDS, MESSAGE_MAX_LENGTH, RETENTION_DAYS
from features.global_chat.entrypoints.commands.message_finder import find_message
from features.global_chat.message_flow.message_actions import ActionResult, ActionStatus
from features.global_chat.runtime import get_runtime
from features.global_chat.safety.guards import Verdict

ACTION_EDIT: str = "edit"  # the values of the two choices of `/global-chat message`
ACTION_DELETE: str = "delete"
ACTION_PARAMETER: str = str(cmd("commands.global_chat.message.parameters.action.name"))
"""The name Discord sends for the action (it is in the default language, whatever language the user sees)."""


def action_text(language: SupportedLanguage, result: ActionResult, action: str = "edit") -> str:
    """What the user is told after they tried to edit or delete a message."""
    match result.status:
        case ActionStatus.DONE:
            return translate(language, f"global_chat.actions.{action}.success")
        case ActionStatus.NOT_YOURS:
            return translate(language, "global_chat.actions.not_yours")
        case ActionStatus.PENDING:
            return translate(language, "global_chat.actions.pending")
        case ActionStatus.TOO_OLD:
            return translate(language, "global_chat.actions.too_old", minutes=EDIT_WINDOW_SECONDS // 60)
        case ActionStatus.REJECTED:
            verdict: Verdict | None = result.verdict
            key: str = verdict.hint_key if verdict and verdict.hint_key in ("empty", "too_long") else "default"
            variables: dict[str, Any] = dict(verdict.variables) if verdict else {}
            reason: str = translate(language, f"global_chat.actions.reason.{key}", **variables)
            return translate(language, "global_chat.actions.edit.rejected", reason=reason)
        case _:
            return translate(language, "global_chat.actions.not_found", days=RETENTION_DAYS)


class EditMessageModal(Modal):
    """The form to edit a message, filled with its text."""

    def __init__(self, language: SupportedLanguage, record: MessageRecord) -> None:
        """Pre-fill the field with the text of the message."""
        super().__init__(title=translate(language, "global_chat.actions.edit.title"))
        self.language: SupportedLanguage = language
        self.message_id: int = record.id
        self.text_input: TextInput = TextInput(
            label=translate(language, "global_chat.actions.edit.label"),
            style=TextStyle.paragraph,
            required=bool(not record.attachments),
            max_length=MESSAGE_MAX_LENGTH,
            default=record.content or None,
        )
        self.add_item(self.text_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Edit the message with the new text and tell the user how it went."""
        await interaction.response.defer(ephemeral=True)
        result: ActionResult = await get_runtime().actions.edit_own(
            interaction.user.id, self.message_id, self.text_input.value
        )
        await interaction.followup.send(action_text(self.language, result), ephemeral=True)


async def edit_message(interaction: Interaction, message: str) -> None:
    """Open the form to edit a message, or say why that is not possible."""
    language: SupportedLanguage = await get_language(interaction)
    record: MessageRecord | None = await find_message(interaction.guild_id, message)

    problem: ActionStatus | None = None
    if record is None:
        problem = ActionStatus.NOT_FOUND
    elif record.author_id != interaction.user.id:
        problem = ActionStatus.NOT_YOURS
    elif (utc_now() - record.created_at).total_seconds() > EDIT_WINDOW_SECONDS:
        problem = ActionStatus.TOO_OLD
    elif record.status is MessageStatus.PENDING:
        problem = ActionStatus.PENDING

    if problem is not None or record is None:
        await interaction.response.send_message(
            action_text(language, ActionResult(problem or ActionStatus.NOT_FOUND)), ephemeral=True
        )
        return

    await interaction.response.send_modal(EditMessageModal(language, record))


async def delete_message(interaction: Interaction, message: str) -> None:
    """Delete a message on all servers and say how it went."""
    language: SupportedLanguage = await get_language(interaction)
    await interaction.response.defer(ephemeral=True)

    record: MessageRecord | None = await find_message(interaction.guild_id, message)
    result: ActionResult = (
        await get_runtime().actions.delete_own(interaction.user.id, record.id)
        if record is not None
        else ActionResult(ActionStatus.NOT_FOUND)
    )
    await interaction.followup.send(action_text(language, result, "delete"), ephemeral=True)

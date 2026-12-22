import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from logging import Logger
from typing import Any

from discord import ButtonStyle, Colour, Forbidden, HTTPException, Interaction, Message, NotFound, SeparatorSpacing
from discord.ui import ActionRow, Button, Container, LayoutView, MediaGallery, Separator, TextDisplay

from core.db.repositories.global_chat.user_repository import list_verified_users, verify_user
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.banner import banner_gallery
from features.global_chat.common.ids import utc_now
from features.global_chat.common.registry import GuildConfig
from features.global_chat.common.sanitize import ping_only
from features.global_chat.config import VERIFICATION_ACCENT_COLOUR, VERIFICATION_TIMEOUT_SECONDS
from features.global_chat.rules.rules import RulesBook
from features.global_chat.safety.guards import Verdict
from features.misc.builder.tasks import run_in_background

logger: Logger = logging.getLogger("discord")


@dataclass(slots=True)
class _Prompt:
    """A prompt that waits for its user: what they wrote, and the message with the button."""

    held: Message
    prompt: Message | None
    view: VerificationView


def _text(language: SupportedLanguage, key: str, **variables: Any) -> str:
    """A text of the verification prompt."""
    return translate(language, f"global_chat.verification.{key}", **variables)


class VerificationView(LayoutView):
    """The prompt a new user gets before their first message is passed on - and a user who has to accept the rules again.

    Its title names the user. It says that writing in the chat means agreeing to the rules (which they read with a command)
    and how the chat works, shows the picture of the Global-Chat and has the button to accept at the very bottom. Only that
    user can use the button."""

    def __init__(self, service: VerificationService, user_id: int, language: SupportedLanguage) -> None:
        """Build the prompt for `user_id`."""
        super().__init__(timeout=VERIFICATION_TIMEOUT_SECONDS)
        self._service: VerificationService = service
        self.user_id: int = user_id
        self.language: SupportedLanguage = language

        container: Container = Container(accent_colour=Colour(VERIFICATION_ACCENT_COLOUR))
        container.add_item(TextDisplay(_text(language, "title", mention=f"<@{user_id}>")))
        container.add_item(TextDisplay(_text(language, "consent")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        container.add_item(TextDisplay(_text(language, "how")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        banner: MediaGallery | None = banner_gallery(language)
        if banner is not None:
            container.add_item(banner)

        button: Button = Button(style=ButtonStyle.success, label=_text(language, "accept"))
        button.callback = self._on_accept  # type: ignore[method-assign]
        row: ActionRow = ActionRow()
        row.add_item(button)
        container.add_item(row)
        self.add_item(container)

    async def interaction_check(self, interaction: Interaction) -> bool:
        """Only the user the prompt is for may answer it."""
        if interaction.user.id == self.user_id:
            return True

        await interaction.response.send_message(_text(self.language, "not_for_you"), ephemeral=True)
        return False

    async def _on_accept(self, interaction: Interaction) -> None:
        await self._service.accept(interaction, self)

    async def on_timeout(self) -> None:
        """Nobody answered: the prompt and the message that waits are discarded."""
        await self._service.expire(self.user_id)


class VerificationService:
    """Makes sure every user has agreed to the rules and seen how the Global-Chat works before their first message is sent.

    A user who is not verified yet gets one prompt; their message is held (it stays in the channel, nothing is passed on)
    until they accept. Then the message goes its way, the prompt is removed and the user is remembered for good (in memory
    and in the database). Whoever does not answer in `VERIFICATION_TIMEOUT_SECONDS` loses the message and the prompt.
    """

    def __init__(self, process: Callable[[Message], Awaitable[None]], rules: RulesBook) -> None:
        """`process` takes a held message once its author is verified (it is the message path again from the start);
        `rules` are the rules whose version a user must have accepted."""
        self._process = process
        self.rules: RulesBook = rules
        self.verified: dict[int, int] = {}
        """The users that accepted the rules, with the version of the rules they accepted."""
        self._prompts: dict[int, _Prompt] = {}

    async def load(self) -> None:
        """Remember the users the database knows as verified."""
        self.verified = {record.user_id: record.rules_version for record in await list_verified_users()}

    def is_verified(self, user_id: int) -> bool:
        """Whether a user accepted the current rules (the Global-Team can ask everybody to accept them again)."""
        return self.verified.get(user_id, 0) >= self.rules.version

    async def guard(self, message: Message, config: GuildConfig) -> Verdict | None:
        """The guard of the message path: lets a verified user pass, holds the first message of everybody else and asks them
        to accept - once; what they write while that is open is turned down."""
        user_id: int = message.author.id
        if self.is_verified(user_id):
            return None

        if user_id in self._prompts:
            return Verdict("verification_pending")

        view: VerificationView = VerificationView(self, user_id, config.language)
        prompt = _Prompt(message, None, view)
        self._prompts[user_id] = prompt
        try:
            prompt.prompt = await message.channel.send(
                view=view, reference=message, mention_author=False, allowed_mentions=ping_only(user_id)
            )
        except Forbidden, HTTPException:
            self._prompts.pop(user_id, None)
            logger.info("Could not send the verification prompt in channel %s", message.channel.id)
            return Verdict("error")

        return Verdict(keep_message=True)

    async def accept(self, interaction: Interaction, view: VerificationView) -> None:
        """The user pressed the button: remember them, remove the prompt and send the message that waited."""
        user_id: int = view.user_id
        version: int = self.rules.version
        # noinspection PyBroadException
        try:
            await verify_user(user_id, version, utc_now())
        except Exception:
            logger.exception("Could not store the verification of user %s", user_id)
            await interaction.response.send_message(_text(view.language, "failed"), ephemeral=True)
            return

        self.verified[user_id] = version
        prompt: _Prompt | None = self._prompts.pop(user_id, None)
        view.stop()
        await interaction.response.send_message(_text(view.language, "accepted"), ephemeral=True)

        if prompt is not None:
            await self._discard(prompt.prompt)
            run_in_background(self._resume(prompt.held))

    async def _resume(self, message: Message) -> None:
        """Send the message that waited for its author on its way."""
        await self._process(message)

    async def expire(self, user_id: int) -> None:
        """The user did not answer in time: the prompt and their message are deleted."""
        prompt: _Prompt | None = self._prompts.pop(user_id, None)
        if prompt is None:
            return

        await self._discard(prompt.prompt)
        await self._discard(prompt.held)

    async def close(self) -> None:
        """The bot stops: the prompts (their buttons will not work after a restart) are removed."""
        prompts: list[_Prompt] = list(self._prompts.values())
        self._prompts.clear()
        for prompt in prompts:
            prompt.view.stop()
            await self._discard(prompt.prompt)

    @staticmethod
    async def _discard(message: Message | None) -> None:
        """Delete a message - it may be gone already."""
        if message is None:
            return

        try:
            await message.delete()
        except NotFound, Forbidden, HTTPException:
            logger.info("Could not delete message %s of the verification", message.id)

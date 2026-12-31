import asyncio
from collections.abc import Sequence
from typing import Any

from discord import Colour, Interaction, MediaGalleryItem, SelectOption, SeparatorSpacing
from discord.ui import ActionRow, Container, LayoutView, MediaGallery, Section, Select, Separator, TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import (
    LEVEL_CARD_COLOUR_LEVEL,
    MENU_TIMEOUT_SECONDS,
    MESSAGE_COLOUR_LEVEL,
    RANK_NAME_LEVEL,
    RANK_PATH_FILENAME,
    RANK_THUMBNAIL_SIZE,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.shared import ATTACHMENT_SCHEME, SizedThumbnail
from features.global_chat.entrypoints.commands.navigation import back_button
from features.global_chat.levels.rank_path import PathStep, draw_rank_path
from features.global_chat.levels.ranks import RANKS, Rank, next_rank, rank_name_of, rank_of
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.interactive.editor.screens.controls import Callback


def _text(language: SupportedLanguage, key: str, /, count: int | None = None, **variables: Any) -> str:
    return translate(language, f"global_chat.ranks.{key}", count, **variables)


def perks_of(language: SupportedLanguage, rank: Rank) -> list[str]:
    """What `rank` brings that the rank below it does not have."""
    place: int = RANKS.index(rank)
    below: Rank | None = RANKS[place - 1] if place else None
    perks: list[str] = []
    if below is not None and rank.cooldown_factor < below.cooldown_factor:
        perks.append(_text(language, "perks.faster", percent=round((1 - rank.cooldown_factor) * 100)))
    if below is None or rank.nickname_wait < below.nickname_wait:
        perks.append(_text(language, "perks.nickname", rank.nickname_wait.days))
    if rank.level == LEVEL_CARD_COLOUR_LEVEL:
        perks.append(_text(language, "perks.card_colour"))
    if rank.level == MESSAGE_COLOUR_LEVEL:
        perks.append(_text(language, "perks.message_colour"))
    if rank.level == RANK_NAME_LEVEL:
        perks.append(_text(language, "perks.title"))

    # TODO(ranks): these are not built yet (see the TODOs in `levels/ranks.py`), the page already names them like the others
    perks.extend(_text(language, f"perks.{name}") for name in rank.planned)
    if rank.premium_days:
        perks.append(_text(language, "perks.premium", rank.premium_days))
    return perks


async def rank_picture(language: SupportedLanguage, level: int) -> OutgoingFile:
    """The picture of the way through the ranks as somebody of `level` sees it."""
    runtime: GlobalChatRuntime = get_runtime()
    icons: Sequence[bytes | None] = await asyncio.gather(*(runtime.rank_icons.of(rank) for rank in RANKS))
    steps: list[PathStep] = [
        PathStep(rank.title(language), _text(language, "level", level=rank.level), rank.colour, icon)
        for rank, icon in zip(RANKS, icons, strict=True)
    ]
    own: Rank = rank_of(level)
    drawn: bytes = await asyncio.to_thread(draw_rank_path, steps, RANKS.index(own))
    listed: str = ", ".join(f"{step.name} ({step.level})" for step in steps)
    spoken: str = _text(language, "spoken", rank=own.title(language), ranks=listed)
    return OutgoingFile(RANK_PATH_FILENAME, drawn, description=spoken)


async def open_ranks(interaction: Interaction, language: SupportedLanguage, *, on_back: Callback | None = None) -> None:
    """Show the ranks: in place of the overview they were opened from (`on_back` leads back there), else as a new message.
    Drawing the picture takes a moment, so the interaction is answered first."""
    if on_back is None:
        await interaction.response.defer(ephemeral=True, thinking=True)
    else:
        await interaction.response.defer()
    runtime: GlobalChatRuntime = get_runtime()
    level: int = runtime.experience.level_of(interaction.user.id)
    called: str | None = runtime.preferences.of(interaction.user.id).rank_name
    picture: OutgoingFile = await rank_picture(language, level)
    view = RanksView(language, level, picture, called=called, on_back=on_back)
    if on_back is None:
        await interaction.followup.send(view=view, files=[picture.to_discord()], ephemeral=True)
    else:
        await interaction.edit_original_response(view=view, attachments=[picture.to_discord()])


class RanksView(LayoutView):
    """The way through the ranks, the own rank and below it the next one - or the one chosen from the list. Only the one who
    asked sees it."""

    def __init__(
        self,
        language: SupportedLanguage,
        level: int,
        picture: OutgoingFile,
        *,
        chosen: Rank | None = None,
        called: str | None = None,
        on_back: Callback | None = None,
    ) -> None:
        """Show the ranks to somebody of `level`. `picture` is their way through the ranks (it has to go with the message),
        `chosen` the rank they want to look at, `called` what they call their own rank and `on_back` adds the button that
        leads back to the overview."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.level: int = level
        self.picture: OutgoingFile = picture
        self.called: str | None = called
        self.on_back: Callback | None = on_back
        own: Rank = rank_of(level)
        other: Rank | None = None if chosen is own else chosen

        container: Container = Container(accent_colour=Colour(own.colour))
        container.add_item(TextDisplay(_text(language, "title")))
        container.add_item(TextDisplay(_text(language, "intro")))
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        item = MediaGalleryItem(f"{ATTACHMENT_SCHEME}{picture.filename}", description=picture.description)
        container.add_item(MediaGallery(item))
        container.add_item(self._described("own", own, level, name=rank_name_of(level, called, language)))

        container.add_item(Separator(spacing=SeparatorSpacing.large))
        following: Rank | None = next_rank(level)
        if other is not None:
            container.add_item(self._described("picked", other, other.level))
        elif following is not None:
            container.add_item(self._described("next", following, following.level))
        else:
            container.add_item(TextDisplay(_text(language, "top")))

        container.add_item(Separator(spacing=SeparatorSpacing.large))
        container.add_item(TextDisplay(_text(language, "pick_hint")))
        options: list[SelectOption] = [
            SelectOption(
                label=_text(language, "option", rank=rank.title(language), level=rank.level),
                value=rank.key,
                description=_text(language, f"about.{rank.key}"),
                emoji=rank.emoji,
                default=rank is other,
            )
            for rank in RANKS
        ]
        self.picker: Select[Any] = Select(placeholder=_text(language, "pick"), options=options)
        self.picker.callback = self._pick  # type: ignore[method-assign]
        container.add_item(ActionRow(self.picker))
        self.add_item(container)

        if on_back is not None:
            self.add_item(ActionRow(back_button(language, on_back)))

    def _described(self, heading: str, rank: Rank, level: int, *, name: str | None = None) -> Section:
        """One rank: its `heading` with its name (`name` if it is called something else) and a `level` (the own one of the
        one looking, else the one the rank begins at), a line for everything it brings, its picture beside them."""
        shown: str = (name or rank.title(self.language)).upper()
        title: str = _text(self.language, heading, emoji=rank.emoji, rank=shown, level=level)
        text: str = "\n".join([title] + [f"-# {perk}" for perk in perks_of(self.language, rank)])
        return Section(TextDisplay(text), accessory=SizedThumbnail(rank.icon_url, picture_size=RANK_THUMBNAIL_SIZE))

    async def _pick(self, interaction: Interaction) -> None:
        """Show the chosen rank below the own one (the own one chosen: the next one again)."""
        chosen: Rank = next(rank for rank in RANKS if rank.key == self.picker.values[0])
        self.stop()
        view = RanksView(self.language, self.level, self.picture, chosen=chosen, called=self.called, on_back=self.on_back)
        await interaction.response.edit_message(view=view, attachments=[self.picture.to_discord()])

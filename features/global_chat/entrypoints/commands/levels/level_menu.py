import asyncio
import logging
import random
from logging import Logger
from typing import Any

from discord import (
    ButtonStyle,
    Colour,
    File,
    Guild,
    Interaction,
    MediaGalleryItem,
    Member,
    SelectDefaultValue,
    SelectDefaultValueType,
    SeparatorSpacing,
    TextStyle,
    User,
)
from discord.ui import (
    ActionRow,
    Button,
    Container,
    Label,
    LayoutView,
    MediaGallery,
    Modal,
    Section,
    Separator,
    TextDisplay,
    TextInput,
    Thumbnail,
    UserSelect,
)

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.config import LEVEL_CARD_COLOUR_LEVEL, LEVEL_CARD_FILENAME, MENU_TIMEOUT_SECONDS
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.shared import ATTACHMENT_SCHEME, plain_title
from features.global_chat.entrypoints.commands.member.user_settings import SettingsView
from features.global_chat.entrypoints.commands.navigation import back_button, notice_box, replace_screen, screen_button
from features.global_chat.levels.card import CardTexts, draw_level_card
from features.global_chat.levels.curve import LevelProgress, progress_of
from features.global_chat.levels.experience import UserStats
from features.global_chat.levels.ranks import Rank, card_colour, may_colour_card, next_rank, rank_name_of, rank_of
from features.global_chat.previews.status_avatar import AuthorPicture
from features.global_chat.runtime import GlobalChatRuntime, get_runtime
from features.misc.builder.formatting import format_number
from features.misc.builder.interactive.editor.screens.controls import Callback
from features.misc.builder.validation import convert_to_colour

logger: Logger = logging.getLogger("discord")


def _text(language: SupportedLanguage, key: str, /, count: int | None = None, **variables: Any) -> str:
    return translate(language, f"global_chat.level_menu.{key}", count, **variables)


def card_texts(language: SupportedLanguage, stats: UserStats, position: int | None, called: str | None = None) -> CardTexts:
    """What the level card of a user says. `called` is what they call their rank, if they gave it a name of their own."""
    progress: LevelProgress = progress_of(stats.xp)
    total: str = format_number(language, stats.xp)
    if progress.needed is None:
        remaining: str = _text(language, "card.max_level")
        reached: str = _text(language, "card.experience", xp=total)
    else:
        missing: str = format_number(language, progress.needed - progress.into_level)
        remaining = _text(language, "card.remaining", xp=missing, level=progress.level + 1)
        reached = _text(
            language,
            "card.progress",
            into=format_number(language, progress.into_level),
            needed=format_number(language, progress.needed),
        )

    following: Rank | None = next_rank(progress.level)
    rank_column: tuple[str, str] = (
        (_text(language, "card.top"), _text(language, "card.top_rank"))
        if following is None
        else (
            _text(language, "card.levels", following.level - progress.level),
            _text(language, "card.next_rank", rank=following.title(language)),
        )
    )
    return CardTexts(
        level_label=_text(language, "card.level"),
        level=str(progress.level),
        rank=rank_name_of(progress.level, called, language),
        place_label=_text(language, "card.place"),
        place="–" if position is None else f"#{format_number(language, position)}",
        remaining=remaining,
        progress=reached,
        stats=(
            (total, _text(language, "card.total")),
            (format_number(language, stats.messages), _text(language, "card.messages")),
            rank_column,
        ),
    )


def _has_colour_perk(user_id: int) -> bool:
    """Whether the rank of a user lets them have a colour of their own."""
    return may_colour_card(get_runtime().experience.level_of(user_id))


def _card_colour(user_id: int) -> int:
    """The colour of the level card of a user: theirs if they chose one and their rank (still) lets them."""
    runtime: GlobalChatRuntime = get_runtime()
    return card_colour(runtime.experience.level_of(user_id), runtime.preferences.of(user_id).card_colour)


async def _draw_card(language: SupportedLanguage, user_id: int, stats: UserStats, portrait: bytes | None) -> OutgoingFile:
    """The level card of a user, in their colour."""
    runtime: GlobalChatRuntime = get_runtime()
    called: str | None = runtime.preferences.of(user_id).rank_name
    texts: CardTexts = card_texts(language, stats, runtime.experience.position_of(user_id), called)
    progress: LevelProgress = progress_of(stats.xp)
    share: float = 1.0 if progress.needed is None else progress.into_level / progress.needed
    icon: bytes | None = await runtime.rank_icons.of(rank_of(progress.level))
    drawn: bytes = await asyncio.to_thread(draw_level_card, texts, share, _card_colour(user_id), portrait, icon)
    return OutgoingFile(LEVEL_CARD_FILENAME, drawn, description=texts.spoken())


def _others_to_come_across(guild: Guild | None, *known: int) -> list[Member]:
    """The members of this server who have written in the chat - the only ones chance may choose: nobody is to be found by
    people they share no server with. Without the `known` ones: who is shown, and who looks."""
    if guild is None:
        return []
    found: list[Member] = []
    for user_id in get_runtime().experience.writers():
        member: Member | None = None if user_id in known else guild.get_member(user_id)
        if member is not None:
            found.append(member)
    return found


async def level_screen(
    interaction: Interaction,
    language: SupportedLanguage,
    user: User | Member,
    *,
    on_back: Callback | None = None,
    notice: str | None = None,
    done: bool = False,
) -> tuple[LevelView, list[File]]:
    """The screen of the level of `user` and the files that go with it: the level card, or for somebody who has none their
    picture as the chat shows it. `notice` says what just happened and `done` whether it was carried out."""
    guild: Guild | None = interaction.guild
    member: Member | None = None if guild is None else guild.get_member(user.id)
    shown: User | Member = member or user  # (only the member the bot knows carries the status)
    runtime: GlobalChatRuntime = get_runtime()
    drawn: AuthorPicture | None = await runtime.avatars.picture_of(shown)
    picture: OutgoingFile | None = None if drawn is None else drawn.beside
    stats: UserStats | None = None if shown.bot else runtime.experience.stats_of(shown.id)
    card: OutgoingFile | None = None
    if stats is not None:
        card = await _draw_card(language, shown.id, stats, None if picture is None else picture.data)
        picture = None  # (it is on the card)

    view: LevelView = LevelView(
        language,
        shown,
        card=card,
        picture=picture,
        in_server=member is not None,
        others=bool(_others_to_come_across(guild, user.id, interaction.user.id)),
        own=user.id == interaction.user.id,
        on_back=on_back,
        notice=notice,
        done=done,
    )
    return view, [file.to_discord() for file in (card, picture) if file is not None]


async def open_level(interaction: Interaction, language: SupportedLanguage, *, on_back: Callback | None = None) -> None:
    """Show the own level: in place of the overview it was opened from (`on_back` leads back there), else as a new message.
    Drawing the card takes a moment, so the interaction is answered first."""
    if on_back is None:
        await interaction.response.defer(ephemeral=True, thinking=True)
    else:
        await interaction.response.defer()
    view, files = await level_screen(interaction, language, interaction.user, on_back=on_back)
    if on_back is None:
        await interaction.followup.send(view=view, files=files, ephemeral=True)
    else:
        await interaction.edit_original_response(view=view, attachments=files)


async def _replace_level(
    interaction: Interaction,
    language: SupportedLanguage,
    user: User | Member,
    *,
    on_back: Callback | None,
    notice: str | None = None,
    done: bool = False,
) -> None:
    """Put the level of `user` in place of the screen the interaction came from (it is deferred already)."""
    view, files = await level_screen(interaction, language, user, on_back=on_back, notice=notice, done=done)
    await interaction.edit_original_response(view=view, attachments=files)


class LevelView(LayoutView):
    """The level of a user as a card - rank, level, experience, messages and place in the leaderboard - with a list and a
    button to look at the level of somebody else. On the own one there are the buttons to the settings and to the colour of
    the card. Only the one who asked sees it."""

    def __init__(
        self,
        language: SupportedLanguage,
        user: User | Member,
        *,
        card: OutgoingFile | None = None,
        picture: OutgoingFile | None = None,
        in_server: bool = True,
        others: bool = False,
        own: bool = True,
        on_back: Callback | None = None,
        notice: str | None = None,
        done: bool = False,
    ) -> None:
        """Show the level of `user`. `card` is their level card (nobody without experience has one), else `picture` their
        picture as the chat draws it (without it the plain one is shown); either file has to go with the message.
        `in_server` says whether Discord can show them as chosen in the list (somebody of another server it cannot), `others`
        whether chance has somebody else to choose and `own` whether it is the level of the one looking. `on_back` adds the
        button that leads back to where it was opened, `notice` says what just happened (`done`: it was carried out)."""
        super().__init__(timeout=MENU_TIMEOUT_SECONDS)
        self.language: SupportedLanguage = language
        self.user: User | Member = user
        self.on_back: Callback | None = on_back

        runtime: GlobalChatRuntime = get_runtime()
        name: str = plain_title(runtime.preferences.of(user.id).nickname or user.display_name)

        container: Container = Container(accent_colour=Colour(_card_colour(user.id)))
        if card is None:
            note: str = _text(language, "bot") if user.bot else _text(language, "none", name=name)
            avatar: str = user.display_avatar.url if picture is None else f"{ATTACHMENT_SCHEME}{picture.filename}"
            title: TextDisplay[Any] = TextDisplay(_text(language, "title", name=name))
            container.add_item(Section(title, TextDisplay(note), accessory=Thumbnail(avatar)))
        else:
            container.add_item(TextDisplay(_text(language, "title", name=name)))
            item = MediaGalleryItem(f"{ATTACHMENT_SCHEME}{card.filename}", description=card.description)
            container.add_item(MediaGallery(item))

        if own:
            self._add_own_buttons(container, has_card=card is not None)
        container.add_item(Separator(spacing=SeparatorSpacing.large))
        self._add_choice(container, in_server=in_server, others=others)
        self.add_item(container)

        if notice:
            self.add_item(notice_box(notice, done=done))
        if on_back is not None:
            self.add_item(ActionRow(back_button(language, on_back)))

    def _add_own_buttons(self, container: Container, *, has_card: bool) -> None:
        """The way to the settings and, where there is a card, the button for its colour - off, with the reason below,
        until the rank of the user has that perk."""
        unlocked: bool = _has_colour_perk(self.user.id)
        label: str = translate(self.language, "global_chat.menu.pages.settings")
        buttons: list[Button[Any]] = [screen_button(label, self._settings, emoji="🔧")]  # (as on the overview)
        if has_card:
            label = _text(self.language, "colour")
            buttons.append(
                screen_button(label, self._ask_colour, emoji="🎨", style=ButtonStyle.primary, disabled=not unlocked)
            )
        container.add_item(ActionRow(*buttons))
        if has_card and not unlocked:
            container.add_item(TextDisplay(_text(self.language, "colour_locked_hint", level=LEVEL_CARD_COLOUR_LEVEL)))

    def _add_choice(self, container: Container, *, in_server: bool, others: bool) -> None:
        """The list to look at somebody else, and the button that leaves the choice to chance."""
        language: SupportedLanguage = self.language
        chosen: list[SelectDefaultValue] = [SelectDefaultValue(id=self.user.id, type=SelectDefaultValueType.user)]
        picker: UserSelect[Any] = UserSelect(placeholder=_text(language, "pick"), default_values=chosen if in_server else [])
        picker.callback = self._pick  # type: ignore[method-assign]
        self.picker: UserSelect[Any] = picker

        chance: Button[Any] = screen_button(_text(language, "random"), self._random, emoji="🎲", disabled=not others)
        self.random_button: Button[Any] = chance
        hint: str = _text(language, "random_hint" if others else "random_none")  # (why the button is off)

        container.add_item(TextDisplay(_text(language, "pick_hint")))
        container.add_item(ActionRow(picker))
        container.add_item(Section(TextDisplay(hint), accessory=chance))

    async def _settings(self, interaction: Interaction) -> None:
        """Show the settings in place of the level; their way back leads here again."""
        language: SupportedLanguage = self.language
        on_back: Callback | None = self.on_back

        async def return_here(back: Interaction) -> None:
            await back.response.defer()
            await _replace_level(back, language, back.user, on_back=on_back)

        runtime: GlobalChatRuntime = get_runtime()
        level: int = runtime.experience.level_of(interaction.user.id)
        view = SettingsView(language, interaction.user, runtime.preferences, level=level, on_back=return_here)
        await replace_screen(interaction, {"view": view, "attachments": []})

    async def _ask_colour(self, interaction: Interaction) -> None:
        """Open the window for the colour of the card."""
        await interaction.response.send_modal(CardColourModal(self, interaction.user.id))

    async def _pick(self, interaction: Interaction) -> None:
        """Show the level of the chosen user instead."""
        chosen: User | Member = self.picker.values[0]
        await interaction.response.defer()
        await _replace_level(interaction, self.language, chosen, on_back=self.on_back)

    async def _random(self, interaction: Interaction) -> None:
        """Show the level of a member of this server chosen by chance instead."""
        await interaction.response.defer()
        others: list[Member] = _others_to_come_across(interaction.guild, self.user.id, interaction.user.id)
        # (if they left since the screen was drawn, it is drawn anew: with the button off and saying why)
        chosen: User | Member = random.choice(others) if others else self.user
        await _replace_level(interaction, self.language, chosen, on_back=self.on_back)


class CardColourModal(Modal):
    """The window the colour of the level card is typed into; left empty it is the usual one again."""

    def __init__(self, level: LevelView, user_id: int) -> None:
        """It starts with the colour the user has; `level` is the screen that is drawn anew afterwards."""
        language: SupportedLanguage = level.language
        super().__init__(title=_text(language, "colour_modal.title"), timeout=MENU_TIMEOUT_SECONDS)
        self.level: LevelView = level
        chosen: int | None = get_runtime().preferences.of(user_id).card_colour
        self.colour_input: TextInput = TextInput(
            style=TextStyle.short,
            required=False,
            max_length=30,
            placeholder=str(Colour(rank_of(get_runtime().experience.level_of(user_id)).colour)),
            default=None if chosen is None else str(Colour(chosen)),
        )
        self.add_item(
            Label(
                text=_text(language, "colour_modal.label"),
                description=_text(language, "colour_modal.description"),
                component=self.colour_input,
            )
        )

    async def on_submit(self, interaction: Interaction) -> None:
        """Take the colour, or say why not, and show the card as it is then."""
        language: SupportedLanguage = self.level.language
        await interaction.response.defer()

        text: str = self.colour_input.value.strip()
        colour: int | None = None
        problem: str | None = None
        if text:
            try:
                colour = convert_to_colour(text).value
            except ValueError:
                problem = "colour_invalid"
        # (the screen may be older than a loss of the rank; going back to the usual colour is always possible)
        if colour is not None and not _has_colour_perk(interaction.user.id):
            problem = "colour_locked"
        if problem is None:
            # noinspection PyBroadException
            try:
                await get_runtime().preferences.set_card_colour(interaction.user.id, colour)
            except Exception:
                logger.exception("Could not store the card colour of user %s", interaction.user.id)
                problem = "colour_failed"

        key: str = problem or ("colour_reset" if colour is None else "colour_saved")
        notice: str = _text(language, key, level=LEVEL_CARD_COLOUR_LEVEL)
        await _replace_level(
            interaction, language, interaction.user, on_back=self.level.on_back, notice=notice, done=problem is None
        )

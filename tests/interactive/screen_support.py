import warnings
from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
from discord import Member, Role
from discord.ui import Button, Container, Item, Separator, TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.models import Action
from features.misc.builder.session import AnyView as AnyView
from tests.interactive.fakes import sample_author, sample_channel

LANGUAGE = SupportedLanguage.ENGLISH


def embed_session(language: SupportedLanguage = LANGUAGE) -> BuilderSession:
    """A session of the embed builder."""
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=language,
    )


def container_session(language: SupportedLanguage = LANGUAGE) -> ContainerBuilderSession:
    """A session of the container builder."""
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=language,
    )


def make_interaction() -> MagicMock:
    """An interaction by a member that records what the bot answers with.

    A modal that has to look at a file defers the interaction (`response.defer`); from then on the screen is changed with
    `edit_original_response`. Both ways are recorded as `response.edit_message` - what was shown is read from there,
    whichever way it got there.
    """
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.user = MagicMock(spec=Member)

    async def defer(**_: Any) -> None:
        interaction.response.type = discord.InteractionResponseType.deferred_message_update

    interaction.response.defer = AsyncMock(side_effect=defer)
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.edit_original_response = interaction.response.edit_message
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def shown_view(interaction: MagicMock) -> Any:
    """The screen the bot answered `interaction` with - whichever of the screens of either builder that is."""
    return interaction.response.edit_message.await_args_list[-1].kwargs["view"]


def view_text(view: AnyView) -> str:
    """All the texts of a screen: its embeds (title, description, fields) - or the text displays of a layout."""
    if hasattr(view, "info_embed"):
        return "\n".join(
            f"{e.title or ''}\n{e.description or ''}\n" + "\n".join(f"{f.name}\n{f.value}" for f in e.fields)
            for e in vars(view)["embeds"]
        )
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def box_parts(view: AnyView) -> list[str]:
    """The texts of the info box of a container screen, in order; a divider line between them is "---"."""
    box = next(child for child in view.children if isinstance(child, Container))
    return ["---" if isinstance(child, Separator) else text_of(child) for child in box.children]


def children_of(view: AnyView, kind: type) -> list:
    """The controls of exactly this class on a screen."""
    return [child for child in view.walk_children() if type(child) is kind]


def input_label(item: discord.ui.Item) -> str | None:
    """The question of a text field that sits in a modal on its own (not inside a `Label`).

    discord.py deprecates reading it, in favour of wrapping the field in a `Label` - the modals of the builders keep
    some fields unwrapped on purpose (that is the form in which Discord reliably pre-fills them) and these tests check
    what such a field asks, so the warning is of no use here."""
    # discord.py raises its own warning filter for the deprecation ("always"), which an "ignore" filter cannot beat - so
    # the warning is recorded, and thereby kept from reaching the test report.
    with warnings.catch_warnings(record=True):
        return item.label  # type: ignore[attr-defined]


def only[T](kind: type[T], items: Iterable[object]) -> list[T]:
    """The items that are of this class, as a list of that class."""
    return [item for item in items if isinstance(item, kind)]


def text_of(item: Item[Any]) -> str:
    """The text of a text display."""
    assert isinstance(item, TextDisplay)
    return item.content


def find_button(view: AnyView, label: str) -> Button[Any]:
    """The button with this label."""
    for child in view.walk_children():
        if isinstance(child, Button) and child.label == label:
            return child
    raise LookupError(f"there is no button labelled {label!r} on this screen")


async def click_button(view: AnyView, label: str) -> MagicMock:
    """Press the button with this label; returns the interaction it was pressed with."""
    interaction = make_interaction()
    await find_button(view, label).callback(interaction)
    return interaction


def set_values(select: Any, *values: object) -> None:
    """Choose these values in a dropdown (or picker) - discord.py only fills them in when Discord sends them."""
    select._values = list(values)


async def choose_value(select: discord.ui.Item, *values: object) -> MagicMock:
    """Use a dropdown (or picker) with these values; returns the interaction it was used with."""
    interaction = make_interaction()
    set_values(select, *values)
    await select.callback(interaction)
    return interaction


def component_total(view: AnyView) -> int:
    """How many components Discord counts in a screen: every one of them and everything inside."""

    def count(components: list[dict[str, Any]]) -> int:
        return sum(1 + count(c.get("components", []) + ([c["accessory"]] if "accessory" in c else [])) for c in components)

    return count(view.to_components())


def make_role(role_id: int) -> MagicMock:
    """A role with this id."""
    role = MagicMock(spec=Role)
    role.id = role_id
    return role


def button_item(screens: SimpleNamespace, *actions: Action) -> ItemDraft:
    """A button called "Gamer" in the library of the session of `screens`, with these actions."""
    draft = screens.session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    draft.config.actions.extend(actions)
    return draft

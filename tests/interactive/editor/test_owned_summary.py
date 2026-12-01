from unittest.mock import MagicMock

import discord
import pytest
from discord import ButtonStyle
from discord.ui import ActionRow, Button, Select

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item as place_in_container
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item as place_in_embed
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.editor.overview import owned_counts, owned_text
from features.misc.builder.interactive.models import SelectMode
from tests.interactive.screen_support import AnyView, only

DE, EN = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
MAX_COMPONENTS = 40


def _library() -> tuple[InteractiveLibrary, dict[str, ItemDraft]]:
    library = InteractiveLibrary()
    items = {
        "button": library.new_draft(DraftKind.BUTTON, label="Gamer"),
        "link": library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com"),
        "texts": library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick"),
        "roles": library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES),
        "form": library.new_draft(DraftKind.FORM, label="Apply"),
    }
    return library, items


# ------------------------------------------------------------------ counting


def test_buttons_and_links_are_buttons_and_both_kinds_of_dropdown_are_dropdowns() -> None:
    library, items = _library()

    assert owned_counts(library, [items["button"].id, items["link"].id]) == (2, 0)
    assert owned_counts(library, [items["texts"].id, items["roles"].id]) == (0, 2)
    assert owned_counts(library, [item.id for key, item in items.items() if key != "form"]) == (2, 2)


def test_a_form_is_not_a_button_and_unknown_items_do_not_count() -> None:
    library, items = _library()

    assert owned_counts(library, [items["form"].id, 9999]) == (0, 0)
    assert owned_counts(library, []) == (0, 0)


# ------------------------------------------------------------------ the text


@pytest.mark.parametrize(
    ("language", "buttons", "dropdowns", "expected"),
    [
        (DE, 2, 1, "Besitzt 2 Buttons und 1 Dropdown"),
        (DE, 1, 2, "Besitzt 1 Button und 2 Dropdowns"),
        (DE, 1, 1, "Besitzt 1 Button und 1 Dropdown"),
        (DE, 3, 0, "Besitzt 3 Buttons"),
        (DE, 1, 0, "Besitzt 1 Button"),
        (DE, 0, 4, "Besitzt 4 Dropdowns"),
        (DE, 0, 1, "Besitzt 1 Dropdown"),
        (EN, 2, 1, "Has 2 buttons and 1 dropdown"),
        (EN, 1, 2, "Has 1 button and 2 dropdowns"),
        (EN, 3, 0, "Has 3 buttons"),
        (EN, 0, 1, "Has 1 dropdown"),
    ],
)
def test_the_summary_names_what_exists_and_leaves_out_what_does_not(
    language: SupportedLanguage, buttons: int, dropdowns: int, expected: str
) -> None:
    assert owned_text(language, buttons, dropdowns) == expected


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_nothing_to_say_when_the_message_has_neither(language: SupportedLanguage) -> None:
    assert owned_text(language, 0, 0) is None


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_summary_fits_a_button_label_whatever_the_numbers(language: SupportedLanguage) -> None:
    for buttons, dropdowns in ((25, 0), (0, 25), (12, 13), (24, 1)):
        text = owned_text(language, buttons, dropdowns) or ""
        assert 0 < len(text) <= 80 and "builder." not in text


# ------------------------------------------------------------------ the main screen of the embed builder


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=EN,
    )


def _owned_button(view: AnyView) -> Button | None:
    for child in view.walk_children():
        if isinstance(child, Button) and (child.label or "").startswith("Has "):
            return child
    return None


def test_the_embed_screen_has_no_summary_while_nothing_is_placed() -> None:
    session = _embed_session()
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")  # defined, but not in the message

    assert _owned_button(EmbedBuilderGUI(session)) is None


def test_the_embed_screen_shows_the_summary_below_the_dropdown() -> None:
    session = _embed_session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    place_in_embed(session, gamer, "new_row")
    place_in_embed(session, link, "row:0")
    place_in_embed(session, pick, "new_row")

    view = EmbedBuilderGUI(session)

    owned = _owned_button(view)
    assert owned is not None and owned.label == "Has 2 buttons and 1 dropdown"
    assert owned.disabled and owned.style is ButtonStyle.gray
    dropdown = next(child for child in view.children if isinstance(child, Select))
    owned_row, dropdown_row = owned.row, dropdown.row
    assert owned_row is not None and dropdown_row is not None and owned_row > dropdown_row
    view.to_components()  # nothing Discord would refuse


def test_the_embed_summary_only_counts_what_is_placed() -> None:
    session = _embed_session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    session.library.new_draft(DraftKind.BUTTON, label="Unplaced")
    session.library.new_draft(DraftKind.SELECT, placeholder="Never placed")
    place_in_embed(session, gamer, "new_row")

    owned = _owned_button(EmbedBuilderGUI(session))

    assert owned is not None and owned.label == "Has 1 button"


def test_the_embed_summary_sits_below_the_controls_of_several_embeds() -> None:
    session = _embed_session()
    session.embeds.extend([discord.Embed(title="One"), discord.Embed(title="Two")])
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    place_in_embed(session, gamer, "new_row")

    view = EmbedBuilderGUI(session)

    owned = _owned_button(view)
    controls = [child for child in only(Button, view.children) if child.row == 2]
    assert owned is not None and len(controls) == 3  # the label of the active embed, up and down
    assert owned.row == 3
    view.to_components()


def test_the_embed_summary_is_in_german_too() -> None:
    session = _embed_session()
    session.language = DE
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    place_in_embed(session, pick, "new_row")

    view = EmbedBuilderGUI(session)

    assert any(child.label == "Besitzt 1 Dropdown" for child in view.children if isinstance(child, Button))


# ------------------------------------------------------------------ the main screen of the container builder


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=EN,
    )


def _count(view: AnyView) -> int:
    """How many components the view uses of the 40 a message may have."""
    return sum(1 for _ in view.walk_children())


def test_the_container_screen_has_no_summary_whatever_is_placed() -> None:
    # The buttons and dropdowns sit inside the message the screen previews, so the summary would tell nothing new.
    session = _container_session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    pick = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES)
    pick.add_option("Red")
    session.library.new_draft(DraftKind.BUTTON, label="Unplaced")

    for placed in (False, True):
        if placed:
            assert place_in_container(session, gamer, "new_row:root") is None
            assert place_in_container(session, pick, "new_row:root") is None
        view = MainView(session)

        assert _owned_button(view) is None
        # the only disabled buttons are the previews of the message's own: none of them is a summary
        disabled = [child.label for child in only(Button, view.walk_children()) if child.disabled]
        assert not any((label or "").startswith(("Has ", "Besitzt ")) for label in disabled)
        assert _count(view) <= MAX_COMPONENTS


def test_the_dropdown_is_the_last_row_of_the_container_screen_with_and_without_placed_buttons() -> None:
    session = _container_session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")

    for placed in (False, True):
        if placed:
            assert place_in_container(session, gamer, "new_row:root") is None
        last = MainView(session).children[-1]

        assert isinstance(last, ActionRow) and any(isinstance(child, Select) for child in last.children)

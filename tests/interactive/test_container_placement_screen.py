import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import ActionRow, Button, Container, Select, Separator, TextDisplay

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import (
    NEW_ROW_MESSAGE_VALUE,
    PREVIEW_ROWS,
    UNPLACE_VALUE,
    find_placement,
    message_outline,
    place_item,
    placement_options,
    preview_rows,
)
from features.misc.builder.container.views import interactive as views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from tests.interactive.fakes import sample_author, sample_channel
from tests.interactive.screen_support import AnyView, component_total, set_values, text_of

LANGUAGE = SupportedLanguage.ENGLISH
CUSTOM_EMOJI = "<:docs:123456789012345678>"
OUTLINE_HEADING = "**Layout of the message:**"
MARKED_HINT = "› The selected element is marked in **bold**."


def _session(*, texts: bool = True) -> ContainerBuilderSession:
    """A session; by default with the text every new message starts with, which a button can be placed next to."""
    session = ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=LANGUAGE,
    )
    if not texts:
        session.components.clear()
    return session


def _button(session: ContainerBuilderSession, label: str, emoji: str | None = None) -> ItemDraft:
    return session.library.new_draft(DraftKind.BUTTON, label=label, emoji=emoji)


def _container(session: ContainerBuilderSession) -> ComponentNode:
    container = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER)
    session.components.append(container)
    return container


def _row(session: ContainerBuilderSession, *labels: str, target: str = NEW_ROW_MESSAGE_VALUE) -> list[ItemDraft]:
    """Buttons side by side in a new row (of the message, or the container that `target` names)."""
    drafts = [_button(session, label) for label in labels]
    assert place_item(session, drafts[0], target) is None
    placement = find_placement(session, drafts[0].id)
    assert placement is not None
    for draft in drafts[1:]:
        assert place_item(session, draft, f"row:{placement.node.id}") is None
    return drafts


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _shown(interaction: MagicMock) -> views.PlacementView:
    return interaction.response.edit_message.await_args_list[-1].kwargs["view"]


def _text(view: AnyView) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def _parts(view: AnyView) -> list[str]:
    """The texts of the info box, in order; a divider line between them is "---"."""
    box = next(child for child in view.children if isinstance(child, Container))
    return ["---" if isinstance(child, Separator) else text_of(child) for child in box.children]


def _controls(view: AnyView, kind: type) -> list:
    return [child for child in view.walk_children() if isinstance(child, kind)]


def _rows(view: AnyView) -> list[ActionRow]:
    return [child for child in view.children if isinstance(child, ActionRow)]


def _own_labels(view: AnyView) -> list[str]:
    """The labels of the buttons in the first row of the screen: its own controls."""
    return [child.label or "" for child in _rows(view)[0].children if isinstance(child, Button)]


def _preview_rows(view: AnyView) -> list[list[str]]:
    """The labels of the buttons of the rows below the dropdown: the preview of the placed rows."""
    rows = _rows(view)
    after_select = next(index for index, row in enumerate(rows) if any(isinstance(c, Select) for c in row.children))
    return [[child.label or "" for child in row.children if isinstance(child, Button)] for row in rows[after_select + 1 :]]


async def _press(view: AnyView, label: str) -> MagicMock:
    interaction = _interaction()
    button = next(child for child in _controls(view, Button) if child.label == label)
    await button.callback(interaction)
    return interaction


async def _choose(view: AnyView, value: str) -> MagicMock:
    interaction = _interaction()
    select = _controls(view, Select)[0]
    set_values(select, value)
    await select.callback(interaction)
    return interaction


def _values(session: ContainerBuilderSession, draft: ItemDraft) -> list[str]:
    return [option.value for option in placement_options(session, draft)]


# ------------------------------------------------------------------ the text


def test_the_text_does_not_repeat_where_the_element_is_now() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, docs, NEW_ROW_MESSAGE_VALUE)

    for item in (gamer, docs):  # not placed / placed
        text = _text(views.PlacementView(session, item.id))
        assert "Current place" not in text and "not placed" not in text


def test_the_text_says_what_the_screen_is_for_and_where_a_button_may_go() -> None:
    session = _session()
    gamer = _button(session, "Gamer")

    text = _text(views.PlacementView(session, gamer.id))

    assert text.startswith("### 📍 ~ Place element `Gamer`\n› Choose in the lower dropdown where the selected element")
    assert "› Buttons sit in **rows** - directly in the message or inside a container - or next to a text." in text


def test_the_german_text_is_the_one_both_builders_share() -> None:
    session = _session()
    session.language = SupportedLanguage.GERMAN
    gamer = _button(session, "Gamer")

    text = _text(views.PlacementView(session, gamer.id))

    assert (
        "› Wähle über das untere Dropdown aus, wo das ausgewählte Element in deiner Nachricht platziert werden soll." in text
    )
    assert "builder." not in text


def test_a_custom_emoji_is_not_in_the_title() -> None:
    session = _session()
    docs = _button(session, "Docs", CUSTOM_EMOJI)

    assert _text(views.PlacementView(session, docs.id)).startswith("### 📍 ~ Place element `Docs`\n")


# ------------------------------------------------------------------ the message the buttons are placed in


def _outline(view: AnyView) -> list[str]:
    """The lines of the outline of the message on the screen."""
    return [line for line in _text(view).split("\n") if line.startswith("> ")]


def _full_message(session: ContainerBuilderSession) -> tuple[ItemDraft, ItemDraft]:
    """A message of every kind of part: a text with a button next to it, a container with a text, a divider and a row,
    a gallery, and a row of two buttons. Returns the two buttons of the last row."""
    container = _container(session)
    container.children.append(ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Inside"))
    container.children.append(ComponentNode(id=session.new_id(), kind=ComponentKind.SEPARATOR))
    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY))
    gamer, docs = _row(session, "Gamer", "Docs")
    _row(session, "Rules", target=f"new_row:{container.id}")
    beside = _button(session, "Beside")
    assert place_item(session, beside, "text:1") is None
    return gamer, docs


def test_the_screen_shows_the_whole_message_not_just_the_placed_buttons() -> None:
    session = _session()
    gamer, _docs = _full_message(session)

    lines = _outline(views.PlacementView(session, gamer.id))

    assert len(lines) == 7
    assert lines[0].startswith("> 📝 Text Display 1: ") and lines[0].endswith(" ➜ Beside")  # the button beside the text
    assert lines[1] == "> 📦 Container 1: Inside"
    assert lines[2:5] == ["> ┣ 📝 Text Display 2: Inside", "> ┣ 📏 Separator 1: visible", "> ┗ 🔘 Row 1: Rules"]
    assert lines[5].startswith("> 🖼️ Media Gallery 1")
    assert lines[6] == "> 🔘 Row 1: **Gamer** · Docs"  # the rows of the message follow the order of the message


def test_the_outline_has_a_heading_that_does_not_speak_of_placed_elements() -> None:
    session = _session()
    gamer = _button(session, "Gamer")

    text = _text(views.PlacementView(session, gamer.id))

    assert f"\n{OUTLINE_HEADING}\n> 📝 Text Display 1: " in text  # also while nothing is placed
    assert "Currently placed elements" not in text


def test_the_outline_is_set_apart_from_the_explanation_by_a_divider() -> None:
    session = _session()
    gamer = _button(session, "Gamer")

    explanation, divider, outline = _parts(views.PlacementView(session, gamer.id))

    assert divider == "---"
    assert explanation.startswith("### 📍") and "Buttons sit in" in explanation
    assert outline.startswith(OUTLINE_HEADING) and "Buttons sit in" not in outline


def test_the_selected_element_is_marked_in_bold_and_the_screen_says_so() -> None:
    session = _session()
    _row(session, "Gamer")
    (docs,) = _row(session, "Docs")
    extra = _button(session, "Extra")

    placed = _text(views.PlacementView(session, docs.id))
    unplaced = _text(views.PlacementView(session, extra.id))

    assert "> 🔘 Row 2: **Docs**" in placed and "> 🔘 Row 1: Gamer" in placed
    assert MARKED_HINT in placed
    assert "**Extra**" not in unplaced and MARKED_HINT not in unplaced  # nothing to mark: it is not in the message


def test_a_button_beside_a_text_is_marked_too() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    assert place_item(session, gamer, "text:1") is None

    assert _outline(views.PlacementView(session, gamer.id))[0].endswith(" ➜ **Gamer**")


def test_the_places_of_the_dropdown_are_numbered_as_in_the_outline() -> None:
    session = _session()
    second = ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Second text")
    session.components.append(second)
    beside = _button(session, "Beside")
    assert place_item(session, beside, "text:1") is None  # the first text has a button already
    extra = _button(session, "Extra")

    view = views.PlacementView(session, extra.id)

    option = next(option for option in _controls(view, Select)[0].options if option.value == f"text:{second.id}")
    assert option.label == "Text Display 2: Second text"  # the first one counts, though it is not on offer
    assert "> 📝 Text Display 2: Second text" in _outline(view)


def test_the_outline_names_the_buttons_with_their_emoji() -> None:
    session = _session()
    first = _button(session, "Gamer", "🎮")
    place_item(session, first, NEW_ROW_MESSAGE_VALUE)
    docs = _button(session, "Docs")

    assert "> 🔘 Row 1: 🎮 Gamer" in _text(views.PlacementView(session, docs.id))


def test_no_hint_while_every_row_can_be_previewed() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS):
        _row(session, f"B{number}")
    last = _button(session, "Last")

    assert "The preview below" not in _text(views.PlacementView(session, last.id))


def test_a_hint_says_when_the_preview_cannot_show_every_row() -> None:
    session = _session()
    rows = PREVIEW_ROWS + 2
    for number in range(rows):
        _row(session, f"B{number}")
    last = _button(session, "Last")

    text = _text(views.PlacementView(session, last.id))

    assert f"› The preview below shows only the first {PREVIEW_ROWS} of {rows} rows." in text
    assert text.count("> 🔘 Row ") == rows  # the outline still lists all of them


def test_a_button_next_to_a_text_is_no_row_and_does_not_count_for_the_hint() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS):
        _row(session, f"B{number}")
    beside = _button(session, "Beside")
    text_node = next(node for node in session.components if node.kind == ComponentKind.TEXT_DISPLAY)
    place_item(session, beside, f"text:{text_node.id}")

    text = _text(views.PlacementView(session, _button(session, "Last").id))

    assert "The preview below" not in text and "➜ Beside" in text
    assert len(preview_rows(session)) == PREVIEW_ROWS


def test_a_message_too_long_for_the_screen_is_cut_and_still_fits() -> None:
    session = _session()
    for number in range(5):  # five full rows of buttons with the longest labels a button may have
        _row(session, *(f"{number}{letter}" + "x" * 78 for letter in "abcde"))
    last = _button(session, "Last")

    view = views.PlacementView(session, last.id)

    assert message_outline(session).rsplit("\n", 1)[-1].startswith("> … and ")
    assert len(_text(view)) <= MAX_V2_TOTAL_TEXT_LENGTH
    view.to_components()  # Discord's own limits are not exceeded


def test_the_outline_of_a_message_without_parts_is_empty() -> None:
    session = _session(texts=False)

    assert message_outline(session) == ""


# ------------------------------------------------------------------ while there is nothing to choose from


def test_while_the_message_offers_one_place_there_is_a_question_instead_of_a_dropdown() -> None:
    session = _session(texts=False)
    gamer = _button(session, "Gamer")

    view = views.PlacementView(session, gamer.id)

    assert _controls(view, Select) == []
    assert _own_labels(view) == ["Yes, place it!", "No, go back!"]
    assert "Are you sure you want to place the element in the message?" in _text(view)
    assert "Layout of the message" not in _text(view) and "Buttons sit in" not in _text(view)


def test_the_question_is_the_one_both_builders_ask() -> None:
    session = _session(texts=False)
    session.language = SupportedLanguage.GERMAN
    gamer = _button(session, "Gamer")

    view = views.PlacementView(session, gamer.id)

    assert "In deiner Nachricht existiert noch kein klickbares Element." in _text(view)
    assert _own_labels(view) == ["Ja, platzieren!", "Nein, zurück!"]


def test_a_text_to_put_the_button_next_to_makes_it_a_dropdown_again() -> None:
    session = _session()  # the message starts with a text
    gamer = _button(session, "Gamer")

    view = views.PlacementView(session, gamer.id)

    assert _controls(view, Select) and _own_labels(view) == ["Back"]
    assert _values(session, gamer) == [NEW_ROW_MESSAGE_VALUE, "text:1"]


def test_a_container_to_put_a_row_in_makes_it_a_dropdown_again() -> None:
    session = _session(texts=False)
    container = _container(session)
    gamer = _button(session, "Gamer")

    view = views.PlacementView(session, gamer.id)

    assert _controls(view, Select)
    assert _values(session, gamer) == [NEW_ROW_MESSAGE_VALUE, f"new_row:{container.id}"]


async def test_yes_places_the_element_in_a_new_row_of_the_message_and_stays_on_the_screen() -> None:
    session = _session(texts=False)
    gamer = _button(session, "Gamer")

    interaction = await _press(views.PlacementView(session, gamer.id), "Yes, place it!")

    placement = find_placement(session, gamer.id)
    assert placement is not None and placement.node.item_ids == [gamer.id] and placement.parent is None
    shown = _shown(interaction)
    assert isinstance(shown, views.PlacementView)
    assert _controls(shown, Select) and "> 🔘 Row 1: **Gamer**" in _text(shown)  # now there is a row in the message


async def test_no_goes_back_and_places_nothing() -> None:
    session = _session(texts=False)
    gamer = _button(session, "Gamer")

    interaction = await _press(views.PlacementView(session, gamer.id), "No, go back!")

    assert find_placement(session, gamer.id) is None
    assert isinstance(_shown(interaction), views.InteractiveHubView)


async def test_yes_that_does_not_work_says_why_and_asks_again() -> None:
    session = _session(texts=False)
    gamer = _button(session, "Gamer")
    session.webhook = SimpleNamespace(enabled=True)  # type: ignore[assignment]  # a webhook sender only sends links

    interaction = await _press(views.PlacementView(session, gamer.id), "Yes, place it!")

    shown = _shown(interaction)
    assert find_placement(session, gamer.id) is None
    assert _own_labels(shown) == ["Yes, place it!", "No, go back!"]
    assert "Custom Sender Active" in _text(shown)


# ------------------------------------------------------------------ choosing a place


async def test_choosing_a_place_keeps_the_user_on_the_screen() -> None:
    session = _session()
    (gamer,) = _row(session, "Gamer")
    docs = _button(session, "Docs")
    view = views.PlacementView(session, docs.id)

    interaction = await _choose(view, NEW_ROW_MESSAGE_VALUE)

    shown = _shown(interaction)
    assert isinstance(shown, views.PlacementView)
    assert "> 🔘 Row 1: Gamer\n> 🔘 Row 2: **Docs**" in _text(shown)
    assert preview_rows(session) == [[gamer], [docs]]


async def test_taking_the_element_out_stays_on_the_screen_too() -> None:
    session = _session()
    _row(session, "Gamer")
    (docs,) = _row(session, "Docs")

    interaction = await _choose(views.PlacementView(session, docs.id), UNPLACE_VALUE)

    assert find_placement(session, docs.id) is None and isinstance(_shown(interaction), views.PlacementView)


async def test_a_choice_that_fails_stays_on_the_screen_with_the_reason() -> None:
    session = _session()
    _row(session, "Gamer")
    select = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")  # a dropdown without options

    interaction = await _choose(views.PlacementView(session, select.id), NEW_ROW_MESSAGE_VALUE)

    shown = _shown(interaction)
    assert isinstance(shown, views.PlacementView) and "Dropdown Empty" in _text(shown)
    assert find_placement(session, select.id) is None


# ------------------------------------------------------------------ only what changes something


def test_an_element_that_is_alone_in_the_last_row_is_not_offered_a_new_row() -> None:
    session = _session(texts=False)
    (gamer,) = _row(session, "Gamer")

    assert _values(session, gamer) == [UNPLACE_VALUE]  # neither a new row nor its own row would change anything


def test_a_text_after_the_row_leaves_it_somewhere_to_go() -> None:
    session = _session()
    (gamer,) = _row(session, "Gamer")  # the row comes after the text

    assert _values(session, gamer) == [UNPLACE_VALUE, "text:1"]


def test_an_element_in_a_row_that_is_not_the_last_node_can_move_to_a_new_row_at_the_end() -> None:
    session = _session(texts=False)
    (gamer,) = _row(session, "Gamer")
    _container(session)  # the row is followed by something now

    assert NEW_ROW_MESSAGE_VALUE in _values(session, gamer)
    assert place_item(session, gamer, NEW_ROW_MESSAGE_VALUE) is None
    assert session.components[-1].kind is ComponentKind.ACTION_ROW  # it moved behind the container


def test_a_button_next_to_a_text_is_not_offered_that_text_again() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    assert place_item(session, gamer, "text:1") is None

    assert _values(session, gamer) == [UNPLACE_VALUE, NEW_ROW_MESSAGE_VALUE]


def test_an_element_that_shares_its_row_can_go_to_a_new_row_but_not_to_its_own() -> None:
    session = _session(texts=False)
    _gamer, docs = _row(session, "Gamer", "Docs")
    row = find_placement(session, docs.id)
    assert row is not None

    values = _values(session, docs)

    assert NEW_ROW_MESSAGE_VALUE in values and UNPLACE_VALUE in values
    assert f"row:{row.node.id}" not in values  # it is the last of its row: that changes nothing


def test_a_new_element_is_offered_every_row_with_room() -> None:
    session = _session(texts=False)
    _row(session, "A")
    _row(session, "B")
    extra = _button(session, "Extra")

    rows = [node.id for node in session.components if node.kind is ComponentKind.ACTION_ROW]

    assert _values(session, extra) == [NEW_ROW_MESSAGE_VALUE, *(f"row:{row}" for row in rows)]


def _shape(session: ContainerBuilderSession) -> list[tuple[object, ...]]:
    """The layout without the ids of its rows."""
    shape: list[tuple[object, ...]] = []
    for node in session.components:
        if node.kind is ComponentKind.ACTION_ROW:
            shape.append(("row", tuple(node.item_ids)))
        elif node.kind is ComponentKind.CONTAINER:
            children = [(c.kind, tuple(c.item_ids), c.accessory_item_id, c.content) for c in node.children]
            shape.append(("container", node.id, children))
        else:
            shape.append((node.kind, node.content, node.accessory_item_id))
    return shape


def test_every_offered_choice_really_changes_the_layout() -> None:
    session = _session()
    container = _container(session)
    items = [_button(session, f"B{number}") for number in range(5)]
    place_item(session, items[0], NEW_ROW_MESSAGE_VALUE)
    place_item(session, items[1], f"row:{find_placement(session, items[0].id).node.id}")  # type: ignore[union-attr]
    place_item(session, items[2], f"new_row:{container.id}")
    place_item(session, items[3], "text:1")

    original = copy.deepcopy(session.components)
    for draft in items:
        for value in _values(session, draft):
            session.components[:] = copy.deepcopy(original)  # every choice starts from the same layout
            before = _shape(session)
            assert place_item(session, draft, value) is None, (draft.label, value)
            if value != UNPLACE_VALUE:
                assert _shape(session) != before, (draft.label, value)
        session.components[:] = copy.deepcopy(original)


def test_a_form_has_no_place() -> None:
    session = _session()
    form = session.library.new_draft(DraftKind.FORM, label="Apply")

    assert placement_options(session, form) == []


def test_a_dropdown_is_not_offered_a_text() -> None:
    session = _session()
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")

    assert _values(session, pick) == [NEW_ROW_MESSAGE_VALUE]


# ------------------------------------------------------------------ the preview


def test_the_placed_rows_are_shown_below_the_dropdown() -> None:
    session = _session()
    container = _container(session)
    _row(session, "Gamer", "Docs")
    _row(session, "Rules", target=f"new_row:{container.id}")
    extra = _button(session, "Extra")

    view = views.PlacementView(session, extra.id)

    assert _preview_rows(view) == [["Rules"], ["Gamer", "Docs"]]  # in the order of the message


def test_a_link_and_a_dropdown_are_previewed_as_what_they_are() -> None:
    session = _session()
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    place_item(session, link, NEW_ROW_MESSAGE_VALUE)
    place_item(session, pick, NEW_ROW_MESSAGE_VALUE)
    extra = _button(session, "Extra")

    view = views.PlacementView(session, extra.id)

    link_row, select_row = _rows(view)[-2:]
    assert [child.url for child in link_row.children if isinstance(child, Button)] == ["https://example.com"]
    (preview,) = (child for child in select_row.children if isinstance(child, Select))
    assert [option.label for option in preview.options] == ["Red"]


def test_the_preview_stops_where_the_screen_has_no_more_rows() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS + 2):
        _row(session, f"B{number}")
    last = _button(session, "Last")

    view = views.PlacementView(session, last.id)

    assert _preview_rows(view) == [[f"B{number}"] for number in range(PREVIEW_ROWS)]  # the first rows are the ones shown


def test_the_screen_never_exceeds_discords_limits() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS + 2):
        _row(session, *(f"B{number}{letter}" for letter in "abcde"))
    last = _button(session, "Last")

    view = views.PlacementView(session, last.id, error="Something went wrong")

    assert component_total(view) <= MAX_V2_TOTAL_COMPONENTS
    view.to_components()


def test_the_screen_stays_within_the_limits_when_the_message_has_no_room_left() -> None:
    session = _session()
    for number in range(5):  # five full rows and a sixth with one button use up the components of a message
        _row(session, *(f"B{number}{letter}" for letter in "abcde"))
    _row(session, "Tail")
    last = _button(session, "Last")

    view = views.PlacementView(session, last.id, error="Something went wrong")

    assert placement_options(session, last) == []
    assert component_total(view) <= MAX_V2_TOTAL_COMPONENTS
    assert _controls(view, Select)[0].disabled  # nothing to choose from: the dropdown says so
    view.to_components()


def test_a_row_further_down_is_listed_even_when_it_is_not_previewed() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS + 1):
        _row(session, f"B{number}")
    last_row = f"B{PREVIEW_ROWS}"

    view = views.PlacementView(session, _button(session, "Extra").id)

    assert f"> 🔘 Row {PREVIEW_ROWS + 1}: {last_row}" in _text(view)
    assert [last_row] not in _preview_rows(view)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_text_of_the_screen_exists_in_every_language(language: SupportedLanguage) -> None:
    session = _session(texts=False)
    session.language = language
    gamer = _button(session, "Gamer")
    shown = [views.PlacementView(session, gamer.id)]  # nothing to choose from yet
    session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Hello"))
    for number in range(PREVIEW_ROWS + 1):
        _row(session, f"B{number}")
    shown.append(views.PlacementView(session, gamer.id))  # more rows than the screen can show

    for view in shown:
        assert "builder." not in _text(view)  # a missing translation shows its key
        assert all("builder." not in (button.label or "") for button in _controls(view, Button))
        placeholders = [select.placeholder or "" for select in _controls(view, Select)]
        assert all("builder." not in placeholder for placeholder in placeholders)

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import Button, Select, TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import find_placement, placement_label
from features.misc.builder.container.util.placement import move_in_row as move_in_container_row
from features.misc.builder.container.util.placement import place_item as place_in_container
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import (
    MAX_ROWS,
    NEW_ROW_VALUE,
    PREVIEW_ROWS,
    UNPLACE_VALUE,
    move_in_row,
    place_item,
    placement_options,
)
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from tests.interactive.fakes import sample_author, sample_channel
from tests.interactive.screen_support import AnyView, only, set_values

LANGUAGE = SupportedLanguage.ENGLISH
CUSTOM_EMOJI = "<:docs:123456789012345678>"


def _session() -> BuilderSession:
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=LANGUAGE,
    )


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=LANGUAGE,
    )


def _button(session: BuilderSession | ContainerBuilderSession, label: str, emoji: str | None = None) -> ItemDraft:
    return session.library.new_draft(DraftKind.BUTTON, label=label, emoji=emoji)


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _shown(interaction: MagicMock) -> Any:
    return interaction.response.edit_message.await_args_list[-1].kwargs["view"]


def _controls(view: AnyView, kind: type) -> list:
    return [child for child in view.walk_children() if isinstance(child, kind)]


def _description(view: Any) -> str:
    return view.embeds[0].description or ""


def _target_select(view: AnyView) -> Select:
    """The dropdown that asks where to put the element (not a preview of a placed dropdown)."""
    return next(select for select in _controls(view, Select) if not select.disabled or select.row == 1)


async def _press(view: AnyView, label: str) -> MagicMock:
    interaction = _interaction()
    button = next(child for child in _controls(view, Button) if child.label == label)
    await button.callback(interaction)
    return interaction


async def _choose(select: Select, value: str) -> MagicMock:
    interaction = _interaction()
    set_values(select, value)
    await select.callback(interaction)
    return interaction


# ------------------------------------------------------------------ the title


def test_the_title_names_the_element_in_a_code_span() -> None:
    session = _session()
    gamer = _button(session, "Gamer", "🎮")

    view = embed_views.PlacementView(session, gamer.id)

    assert view.embeds[0].title == "📍 ~ Place element `🎮 Gamer`"


def test_a_custom_emoji_is_not_in_the_title() -> None:
    session = _session()
    docs = _button(session, "Docs", CUSTOM_EMOJI)

    view = embed_views.PlacementView(session, docs.id)

    assert view.embeds[0].title == "📍 ~ Place element `Docs`"
    assert CUSTOM_EMOJI not in (view.embeds[0].title or "")


def test_a_dropdown_without_a_placeholder_is_called_by_what_it_is() -> None:
    session = _session()
    select = session.library.new_draft(DraftKind.SELECT)

    view = embed_views.PlacementView(session, select.id)

    assert view.embeds[0].title == "📍 ~ Place element `Dropdown`"


def test_the_container_screen_names_the_element_in_a_code_span_too() -> None:
    session = _container_session()
    docs = _button(session, "Docs", CUSTOM_EMOJI)
    gamer = _button(session, "Gamer", "🎮")

    shown = [
        next(
            child.content
            for child in container_views.PlacementView(session, item.id).walk_children()
            if isinstance(child, TextDisplay)
        )
        for item in (docs, gamer)
    ]

    assert shown[0].startswith("### 📍 ~ Place element `Docs`\n")
    assert shown[1].startswith("### 📍 ~ Place element `🎮 Gamer`\n")


# ------------------------------------------------------------------ the text


def test_the_text_does_not_repeat_where_the_element_is_now() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, docs, NEW_ROW_VALUE)

    for item in (gamer, docs):  # not placed / placed
        text = _description(embed_views.PlacementView(session, item.id))
        assert "Current place" not in text and "not placed" not in text


def test_the_placed_elements_have_a_bold_heading() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer", "🎮"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)

    text = _description(embed_views.PlacementView(session, docs.id))

    assert "\n\n**Currently placed elements:**\n> Row 1: 🎮 Gamer" in text


def test_no_hint_while_every_row_can_be_shown() -> None:
    session = _session()
    for number in range(PREVIEW_ROWS):
        place_item(session, _button(session, f"B{number}"), NEW_ROW_VALUE)
    last = _button(session, "Last")

    text = _description(embed_views.PlacementView(session, last.id))

    assert "Only the first" not in text


def test_a_hint_says_when_not_every_row_can_be_shown() -> None:
    session = _session()
    for number in range(MAX_ROWS):
        place_item(session, _button(session, f"B{number}"), NEW_ROW_VALUE)
    moved = session.library.get(session.button_rows[0][0])
    assert moved is not None

    view = embed_views.PlacementView(session, moved.id)

    assert f"Only the first {PREVIEW_ROWS} of {MAX_ROWS} rows are shown here." in _description(view)
    assert _description(view).count("> Row ") == MAX_ROWS  # the text still lists all of them


# ------------------------------------------------------------------ while nothing is placed


def test_while_nothing_is_placed_there_is_a_question_instead_of_a_dropdown() -> None:
    session = _session()
    gamer = _button(session, "Gamer")

    view = embed_views.PlacementView(session, gamer.id)

    assert _controls(view, Select) == []
    assert [button.label for button in _controls(view, Button)] == ["Yes, place it!", "No, go back!"]
    assert "Are you sure you want to place the element in the message?" in _description(view)


async def test_yes_places_the_element_in_a_new_row_and_stays_on_the_screen() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    view = embed_views.PlacementView(session, gamer.id)

    interaction = await _press(view, "Yes, place it!")

    assert session.button_rows == [[gamer.id]]
    shown = _shown(interaction)
    assert isinstance(shown, embed_views.PlacementView)
    assert _controls(shown, Select) and "> Row 1: Gamer" in _description(shown)  # now there is a row to choose from


async def test_no_goes_back_and_places_nothing() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    view = embed_views.PlacementView(session, gamer.id)

    interaction = await _press(view, "No, go back!")

    assert session.button_rows == [] and isinstance(_shown(interaction), embed_views.InteractiveHubView)


async def test_yes_that_does_not_work_says_why_and_asks_again() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    session.webhook = SimpleNamespace(enabled=True)  # type: ignore[assignment]  # a webhook sender only sends links
    view = embed_views.PlacementView(session, gamer.id)

    interaction = await _press(view, "Yes, place it!")

    shown = _shown(interaction)
    assert session.button_rows == [] and [button.label for button in _controls(shown, Button)] == [
        "Yes, place it!",
        "No, go back!",
    ]
    assert len(shown.embeds) == 2  # the error is shown below the info text


# ------------------------------------------------------------------ choosing a place


async def test_choosing_a_place_keeps_the_user_on_the_screen() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    view = embed_views.PlacementView(session, docs.id)

    interaction = await _choose(_target_select(view), NEW_ROW_VALUE)

    assert session.button_rows == [[gamer.id], [docs.id]]
    shown = _shown(interaction)
    assert isinstance(shown, embed_views.PlacementView)
    assert "> Row 2: Docs" in _description(shown)


async def test_choosing_a_row_with_room_puts_the_element_next_to_the_others() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    view = embed_views.PlacementView(session, docs.id)

    interaction = await _choose(_target_select(view), "row:0")

    assert session.button_rows == [[gamer.id, docs.id]]
    assert isinstance(_shown(interaction), embed_views.PlacementView)


async def test_taking_the_element_out_stays_on_the_screen_too() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, NEW_ROW_VALUE)
    view = embed_views.PlacementView(session, docs.id)

    interaction = await _choose(_target_select(view), UNPLACE_VALUE)

    assert session.button_rows == [[gamer.id]] and isinstance(_shown(interaction), embed_views.PlacementView)


async def test_a_choice_that_fails_stays_on_the_screen_with_the_reason() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    place_item(session, gamer, NEW_ROW_VALUE)
    select = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")  # a dropdown without options
    view = embed_views.PlacementView(session, select.id)

    interaction = await _choose(_target_select(view), NEW_ROW_VALUE)

    shown = _shown(interaction)
    assert isinstance(shown, embed_views.PlacementView) and len(shown.embeds) == 2
    assert session.button_rows == [[gamer.id]]


async def test_the_container_screen_stays_open_after_a_choice() -> None:
    session = _container_session()
    gamer = _button(session, "Gamer")
    view = container_views.PlacementView(session, gamer.id)
    select = _controls(view, Select)[0]

    interaction = await _choose(select, "new_row:root")

    assert isinstance(_shown(interaction), container_views.PlacementView)
    placement = find_placement(session, gamer.id)
    assert placement is not None and placement.node.item_ids == [gamer.id]


# ------------------------------------------------------------------ only what changes something


def _values(session: BuilderSession, draft: ItemDraft) -> list[str]:
    return [option.value for option in placement_options(session, draft)]


def test_an_element_that_is_alone_in_the_last_row_is_not_offered_a_new_row() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    place_item(session, gamer, NEW_ROW_VALUE)

    assert _values(session, gamer) == [UNPLACE_VALUE]  # neither a new row nor its own row would change anything


def test_an_element_alone_in_another_row_can_still_move_to_a_new_row_at_the_end() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, NEW_ROW_VALUE)

    assert NEW_ROW_VALUE in _values(session, gamer)  # the rows change places
    assert NEW_ROW_VALUE not in _values(session, docs)  # it is in the last row on its own already

    place_item(session, gamer, NEW_ROW_VALUE)
    assert session.button_rows == [[docs.id], [gamer.id]]


def test_an_element_that_shares_its_row_can_go_to_a_new_row() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, "row:0")

    assert _values(session, docs) == [UNPLACE_VALUE, NEW_ROW_VALUE]  # its own row would be the same row


def test_a_new_element_is_offered_a_new_row_and_every_row_with_room() -> None:
    session = _session()
    gamer, docs, extra = _button(session, "Gamer"), _button(session, "Docs"), _button(session, "Extra")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, NEW_ROW_VALUE)

    assert _values(session, extra) == [NEW_ROW_VALUE, "row:0", "row:1"]


def test_every_offered_choice_really_changes_the_layout() -> None:
    session = _session()
    items = [_button(session, f"B{number}") for number in range(4)]
    place_item(session, items[0], NEW_ROW_VALUE)
    place_item(session, items[1], "row:0")
    place_item(session, items[2], NEW_ROW_VALUE)

    for draft in items:
        for value in _values(session, draft):
            before = [list(row) for row in session.button_rows]
            assert place_item(session, draft, value) is None
            assert session.button_rows != before, (draft.label, value)
            session.button_rows[:] = before


def test_a_form_has_no_place() -> None:
    session = _session()
    form = session.library.new_draft(DraftKind.FORM, label="Apply")

    assert placement_options(session, form) == []


# ------------------------------------------------------------------ the preview


def test_the_placed_elements_are_shown_below_the_dropdown_and_cannot_be_used() -> None:
    session = _session()
    gamer = _button(session, "Gamer", "🎮")
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    for item in (gamer, link):
        place_item(session, item, "row:0" if session.button_rows else NEW_ROW_VALUE)
    place_item(session, pick, NEW_ROW_VALUE)
    extra = _button(session, "Extra")

    view = embed_views.PlacementView(session, extra.id)

    previews: list[Any] = []
    for child in view.children:
        row = child.row
        if row is not None and row >= 2:
            previews.append(child)
    assert [(child.row, getattr(child, "label", None) or child.placeholder) for child in previews] == [
        (2, "Gamer"),
        (2, "Docs"),
        (3, "Pick"),
    ]
    assert all(child.disabled for child in previews)
    assert next(child for child in previews if getattr(child, "url", None)).url == "https://example.com"
    assert _target_select(view).row == 1 and not _target_select(view).disabled


def test_the_preview_stops_where_the_screen_has_no_more_rows() -> None:
    session = _session()
    for number in range(MAX_ROWS):
        place_item(session, _button(session, f"B{number}"), NEW_ROW_VALUE)
    moved = session.library.get(session.button_rows[0][0])
    assert moved is not None

    view = embed_views.PlacementView(session, moved.id)

    rows: set[int] = set()
    for child in view.children:
        row = child.row
        if row is not None and row >= 2:
            rows.add(row)
    assert sorted(rows) == [2, 3, 4]  # three rows of the five; the first rows are the ones shown
    shown = [child.label for child in only(Button, view.children) if (child.row or 0) >= 2]
    assert shown == ["B0", "B1", "B2"]
    view.to_components()  # Discord's own limits are not exceeded


def test_the_preview_of_a_dropdown_is_a_dropdown_of_its_options_and_cannot_be_used() -> None:
    session = _session()
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    pick.add_option("Blue")
    place_item(session, pick, NEW_ROW_VALUE)
    extra = _button(session, "Extra")

    view = embed_views.PlacementView(session, extra.id)

    (preview,) = [select for select in _controls(view, Select) if select.row == 2]
    assert [option.label for option in preview.options] == ["Red", "Blue"] and preview.disabled


def test_the_controls_of_the_screen_have_unique_ids() -> None:
    session = _session()
    for number in range(3):
        place_item(session, _button(session, f"B{number}"), "row:0" if session.button_rows else NEW_ROW_VALUE)
    extra = _button(session, "Extra")

    view = embed_views.PlacementView(session, extra.id)

    children: list[Any] = list(view.children)
    ids = [child.custom_id for child in children if getattr(child, "custom_id", None)]
    assert len(ids) == len(set(ids)) and all(custom_id.startswith("embed:") for custom_id in ids)
    view.to_components()


def test_an_error_leaves_room_below_the_preview() -> None:
    session = _session()
    gamer = _button(session, "Gamer")
    place_item(session, gamer, NEW_ROW_VALUE)

    view = embed_views.PlacementView(session, gamer.id, error="Something went wrong")

    assert [embed.description for embed in view.embeds][1] == "Something went wrong"


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_text_of_the_screen_exists_in_every_language(language: SupportedLanguage) -> None:
    session = _session()
    session.language = language
    gamer = _button(session, "Gamer")
    views = [embed_views.PlacementView(session, gamer.id)]  # nothing is placed yet
    for number in range(MAX_ROWS):
        place_item(session, _button(session, f"B{number}"), NEW_ROW_VALUE)
    views.append(embed_views.PlacementView(session, gamer.id))  # more rows than the screen can show

    for view in views:
        embed = view.embeds[0]
        assert "builder." not in f"{embed.title} {embed.description}"  # a missing translation shows its key
        assert all("builder." not in (button.label or "") for button in _controls(view, Button))


# ------------------------------------------------------------------ moving along a row


def _row_of_three(session: BuilderSession) -> list[ItemDraft]:
    """Three buttons side by side in one row."""
    items = [_button(session, name) for name in ("A", "B", "C")]
    place_item(session, items[0], NEW_ROW_VALUE)
    for item in items[1:]:
        place_item(session, item, "row:0")
    return items


def _move_buttons(view: AnyView) -> dict[str, Button]:
    labels = {"Left": "left", "Right": "right"}
    return {labels[child.label]: child for child in _controls(view, Button) if child.label in labels}


def _preview_labels(view: AnyView) -> list[str]:
    """The labels of the buttons shown as the preview of the placed items."""
    own = {"Back", "Left", "Right", "Yes, place it!", "No, go back!"}
    return [child.label or "" for child in _controls(view, Button) if child.label not in own]


def test_nothing_can_be_moved_while_the_element_is_alone_in_its_row() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, NEW_ROW_VALUE)

    for item in (gamer, docs):
        assert _move_buttons(embed_views.PlacementView(session, item.id)) == {}


def test_nothing_can_be_moved_while_the_element_is_not_placed_even_if_others_share_a_row() -> None:
    session = _session()
    _row_of_three(session)
    extra = _button(session, "Extra")

    assert _move_buttons(embed_views.PlacementView(session, extra.id)) == {}


def test_two_elements_in_a_row_can_be_moved_along_it() -> None:
    session = _session()
    gamer, docs = _button(session, "Gamer"), _button(session, "Docs")
    place_item(session, gamer, NEW_ROW_VALUE)
    place_item(session, docs, "row:0")

    first = embed_views.PlacementView(session, gamer.id)
    second = embed_views.PlacementView(session, docs.id)

    assert [button.label for button in _controls(first, Button) if button.row == 0] == ["Back", "Left", "Right"]
    assert _move_buttons(first)["left"].disabled and not _move_buttons(first)["right"].disabled
    assert not _move_buttons(second)["left"].disabled and _move_buttons(second)["right"].disabled


def test_the_element_in_the_middle_can_go_both_ways() -> None:
    session = _session()
    _first, middle, _last = _row_of_three(session)

    buttons = _move_buttons(embed_views.PlacementView(session, middle.id))

    assert not buttons["left"].disabled and not buttons["right"].disabled


async def test_a_move_swaps_the_element_with_its_neighbour_and_stays_on_the_screen() -> None:
    session = _session()
    first, middle, last = _row_of_three(session)
    view = embed_views.PlacementView(session, first.id)

    interaction = await _press(view, "Right")

    assert session.button_rows == [[middle.id, first.id, last.id]]
    shown = _shown(interaction)
    assert isinstance(shown, embed_views.PlacementView)
    assert _preview_labels(shown) == ["B", "A", "C"]  # the preview shows the new order
    assert "> Row 1: B · A · C" in _description(shown)
    assert _move_buttons(shown)["left"].disabled is False  # it is no longer the first


async def test_the_element_can_be_moved_all_the_way_across_and_back() -> None:
    session = _session()
    first, middle, last = _row_of_three(session)

    shown: AnyView = embed_views.PlacementView(session, first.id)
    for _ in range(2):
        shown = _shown(await _press(shown, "Right"))
    assert session.button_rows == [[middle.id, last.id, first.id]] and _move_buttons(shown)["right"].disabled

    for _ in range(2):
        shown = _shown(await _press(shown, "Left"))
    assert session.button_rows == [[first.id, middle.id, last.id]]


async def test_moving_only_changes_the_row_of_the_element() -> None:
    session = _session()
    first, middle, last = _row_of_three(session)
    other = _button(session, "Other")
    place_item(session, other, NEW_ROW_VALUE)

    await _press(embed_views.PlacementView(session, last.id), "Left")

    assert session.button_rows == [[first.id, last.id, middle.id], [other.id]]


def test_moving_stops_at_the_ends_of_the_row() -> None:
    session = _session()
    first, _middle, last = _row_of_three(session)

    assert move_in_row(session, first.id, -1) is False and move_in_row(session, last.id, 1) is False
    assert session.button_rows[0][0] == first.id and session.button_rows[0][-1] == last.id
    assert move_in_row(session, _button(session, "Loose").id, 1) is False  # not placed at all


def test_a_dropdown_has_a_row_to_itself_and_nothing_to_move() -> None:
    session = _session()
    pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
    pick.add_option("Red")
    place_item(session, pick, NEW_ROW_VALUE)

    assert _move_buttons(embed_views.PlacementView(session, pick.id)) == {}


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_move_buttons_exist_in_every_language(language: SupportedLanguage) -> None:
    session = _session()
    session.language = language
    first, _middle, _last = _row_of_three(session)

    labels = [
        child.label or "" for child in _controls(embed_views.PlacementView(session, first.id), Button) if child.row == 0
    ]

    assert len(labels) == 3 and all(label and "buttons." not in label for label in labels)


# ------------------------------------------------------------------ the container builder


def _container_row_of_two(session: ContainerBuilderSession) -> tuple[ItemDraft, ItemDraft, int]:
    """Two buttons side by side in a row of the message; also returns the id of that row."""
    first, second = _button(session, "A"), _button(session, "B")
    assert place_in_container(session, first, "new_row:root") is None
    placement = find_placement(session, first.id)
    assert placement is not None
    assert place_in_container(session, second, f"row:{placement.node.id}") is None
    return first, second, placement.node.id


def _container_buttons(view: AnyView) -> dict[str, Button]:
    labels = {"Left": "left", "Right": "right"}
    return {labels[child.label]: child for child in _controls(view, Button) if child.label in labels}


def test_the_container_screen_offers_moving_once_two_share_a_row() -> None:
    session = _container_session()
    alone = _button(session, "Alone")
    place_in_container(session, alone, "new_row:root")

    assert _container_buttons(container_views.PlacementView(session, alone.id)) == {}

    session = _container_session()
    first, second, _row = _container_row_of_two(session)
    buttons = _container_buttons(container_views.PlacementView(session, first.id))
    assert buttons["left"].disabled and not buttons["right"].disabled
    assert _container_buttons(container_views.PlacementView(session, second.id))["right"].disabled


async def test_the_container_screen_moves_the_element_and_shows_the_row() -> None:
    session = _container_session()
    first, second, _row = _container_row_of_two(session)
    view = container_views.PlacementView(session, first.id)
    assert _preview_labels(view) == ["A", "B"]  # the row the element sits in, below the dropdown

    interaction = await _press(view, "Right")

    shown = _shown(interaction)
    assert isinstance(shown, container_views.PlacementView)
    assert _preview_labels(shown) == ["B", "A"]
    placement = find_placement(session, first.id)
    assert placement is not None and placement.node.item_ids == [second.id, first.id]


def test_the_container_screen_shows_no_row_for_an_element_that_is_not_in_one() -> None:
    session = _container_session()
    loose = _button(session, "Loose")

    assert _preview_labels(container_views.PlacementView(session, loose.id)) == []


def test_the_container_moves_within_its_row_only() -> None:
    session = _container_session()
    first, second, _row = _container_row_of_two(session)

    assert move_in_container_row(session, second.id, -1) is True
    assert move_in_container_row(session, second.id, -1) is False  # at the left end now
    assert move_in_container_row(session, _button(session, "Loose").id, 1) is False
    placement = find_placement(session, first.id)
    assert placement is not None and placement.node.item_ids == [second.id, first.id]


# ------------------------------------------------------------------ where an element sits, in short


def test_the_short_place_names_the_row_message_and_container() -> None:
    session = _container_session()
    in_message, in_container, loose = _button(session, "A"), _button(session, "B"), _button(session, "C")
    place_in_container(session, in_message, "new_row:root")
    container = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER)
    session.components.append(container)
    place_in_container(session, in_container, f"new_row:{container.id}")

    assert placement_label(session, in_message.id) == "Row 1"
    assert placement_label(session, in_container.id) == "Container 1, row 1"
    assert placement_label(session, loose.id) is None


def test_the_short_place_of_a_button_next_to_a_text() -> None:
    session = _container_session()
    beside = _button(session, "A")
    text = next(node for node in session.components if node.kind == ComponentKind.TEXT_DISPLAY)
    assert place_in_container(session, beside, f"text:{text.id}") is None

    assert placement_label(session, beside.id) == "Next to a text"

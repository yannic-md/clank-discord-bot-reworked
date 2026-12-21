from typing import Any

import pytest
from discord import Colour
from discord.ui import ActionRow, Container, Select, Separator, TextDisplay

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH
from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import base
from features.misc.builder.container.views.base import (
    BuilderLayoutView,
    add_button,
    add_select,
    component_count,
    empty_node_container,
    error_container,
    info_container,
    info_separator,
    sections_container,
    send_overflow_notes,
    show,
    track_active_view,
)
from features.misc.builder.interactive.editor.describe import Section
from tests.interactive.screen_support import make_interaction, text_of
from tests.shared_support import (
    erroring_into_the_handler,
    expiring_after_the_message_is_gone,
    expiring_with_a_message,
    expiring_without_a_message,
)


class _Screen(BuilderLayoutView):
    """A screen of the builder, with nothing on it yet."""

    def __init__(self, session: ContainerBuilderSession) -> None:
        super().__init__()
        self.session = session


def _texts(view: BuilderLayoutView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


async def _noop(_interaction: object) -> None:
    return None


# ------------------------------------------------------------------ counting components


def test_a_single_component_counts_with_everything_inside_it() -> None:
    assert component_count(TextDisplay("a")) == 1
    assert component_count(Container(TextDisplay("a"), TextDisplay("b"))) == 3


def test_a_whole_screen_counts_what_it_holds(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_item(TextDisplay("a"))
    view.add_item(Container(TextDisplay("b")))

    assert component_count(view) == 3


# ------------------------------------------------------------------ the preview and Discord's limit for text


def test_a_preview_that_fits_is_left_as_it_is(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(TextDisplay("a" * 100))

    view.to_components()

    assert _texts(view) == ["a" * 100]


def test_the_last_text_of_the_preview_is_cut_first(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(TextDisplay("a" * 3000))
    view.add_preview(TextDisplay("b" * 3000))
    view.add_item(TextDisplay("c" * 100))  # a text of the screen itself is never cut

    components = view.to_components()

    first, second, own = _texts(view)
    assert (first, own) == ("a" * 3000, "c" * 100)
    assert second == "b" * 899 + "…" and len(first) + len(second) + len(own) == MAX_V2_TOTAL_TEXT_LENGTH
    assert components  # what Discord takes


def test_the_texts_before_are_cut_when_the_last_one_is_not_enough(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(TextDisplay("a" * 3000))
    view.add_preview(TextDisplay("b" * 1000))
    view.add_item(TextDisplay("c" * 1500))

    view.to_components()

    first, second, own = _texts(view)
    assert second == "…" and len(first) == 2499 and own == "c" * 1500
    assert sum(len(text) for text in (first, second, own)) == MAX_V2_TOTAL_TEXT_LENGTH


def test_a_text_that_cannot_be_cut_any_further_is_skipped(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(TextDisplay("a" * 4100))
    view.add_preview(TextDisplay("…"))  # nothing left to take away from it

    view.to_components()

    first, second = _texts(view)
    assert second == "…" and len(first) == MAX_V2_TOTAL_TEXT_LENGTH - 1


def test_the_texts_of_a_container_in_the_preview_are_cut_too(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(Container(TextDisplay("a" * 3000), TextDisplay("b" * 3000)))

    view.to_components()

    assert sum(len(text) for text in _texts(view)) == MAX_V2_TOTAL_TEXT_LENGTH


def test_something_without_texts_adds_nothing_to_cut(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_preview(Separator())

    assert view.preview_texts == []


# ------------------------------------------------------------------ timeout and errors


async def test_a_screen_that_was_never_sent_has_nothing_to_disable(session: ContainerBuilderSession) -> None:
    await expiring_without_a_message(_Screen(session))


async def test_the_controls_of_a_sent_screen_are_disabled_when_it_expires(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    buttons: ActionRow[Any] = ActionRow()
    selects: ActionRow[Any] = ActionRow()
    controls = [add_button(buttons, _noop, label="Go"), add_select(selects, _noop, options=[])]
    view.add_item(buttons)
    view.add_item(selects)

    await expiring_with_a_message(view, controls)


async def test_a_message_that_is_gone_does_not_make_the_timeout_fail(session: ContainerBuilderSession) -> None:
    await expiring_after_the_message_is_gone(_Screen(session))


async def test_an_unhandled_error_goes_to_the_error_handler(
    session: ContainerBuilderSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    await erroring_into_the_handler(_Screen(session), monkeypatch, base)


# ------------------------------------------------------------------ boxes for status and errors


def test_a_status_box_sits_above_the_first_row_of_controls(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_item(TextDisplay("Preview"))
    first: ActionRow[Any] = ActionRow()
    second: ActionRow[Any] = ActionRow()
    add_button(first, _noop, label="One")
    add_select(second, _noop, options=[])
    view.add_item(first)
    view.add_item(second)

    view.add_error("Oops")

    kinds = [type(child) for child in view.children]
    assert kinds == [TextDisplay, Container, ActionRow, ActionRow]
    assert view.children[1].accent_colour == Colour.red()  # type: ignore[attr-defined]


def test_a_status_that_does_not_fit_becomes_a_follow_up_message(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    for index in range(MAX_V2_TOTAL_COMPONENTS - 1):
        view.add_item(TextDisplay(str(index)))

    view.add_status(Container(TextDisplay("Line 1"), TextDisplay("Line 2"), accent_colour=Colour.red()))

    assert view.overflow_notes == ["Line 1\nLine 2"]
    assert len(view.children) == MAX_V2_TOTAL_COMPONENTS - 1


def test_the_box_for_an_error_is_red_and_the_one_for_an_info_blurple() -> None:
    assert error_container("Oops").accent_colour == Colour.red()
    assert info_container("Hi").accent_colour == Colour.blurple()


def test_the_info_separator_is_a_visible_line() -> None:
    assert info_separator().visible is True


# ------------------------------------------------------------------ the top of a screen


def test_an_item_for_the_top_goes_above_what_is_on_the_screen(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.add_item(TextDisplay("Below"))
    top: Container[Any] = Container(TextDisplay("Preview"))

    view.add_item_top(top, fallback=lambda: Container(TextDisplay("Too large")))

    assert view.children[0] is top and view.preview_texts == [top.children[0]]
    assert _texts(view) == ["Preview", "Below"]


def test_the_fallback_takes_the_place_of_an_item_that_would_exceed_the_limit(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    for index in range(MAX_V2_TOTAL_COMPONENTS - 5):
        view.add_item(TextDisplay(str(index)))
    huge: Container[Any] = Container(*(TextDisplay("x") for _ in range(8)))

    view.add_item_top(huge, fallback=lambda: Container(TextDisplay("Too large")))

    assert _texts(view)[0] == "Too large" and huge not in view.children
    assert view.preview_texts == []
    assert len(_texts(view)) == MAX_V2_TOTAL_COMPONENTS - 5 + 1


def test_the_first_preview_that_fits_goes_above_what_is_on_the_screen(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    for index in range(MAX_V2_TOTAL_COMPONENTS - 5):
        view.add_item(TextDisplay(str(index)))
    whole: list[Container[Any]] = [Container(*(TextDisplay("w") for _ in range(8)))]
    smaller: list[Container[Any]] = [Container(TextDisplay("s1")), Container(TextDisplay("s2"))]

    view.add_items_top(whole, smaller, fallback=lambda: Container(TextDisplay("Too large")))

    assert view.children[:2] == smaller and view.children[2] is not whole[0]
    assert [text.content for text in view.preview_texts] == ["s1", "s2"]


def test_the_best_preview_is_taken_when_it_fits(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    first: list[Container[Any]] = [Container(TextDisplay("a"))]
    second: list[Container[Any]] = [Container(TextDisplay("b"))]

    view.add_items_top(first, second, fallback=lambda: Container(TextDisplay("Too large")))

    assert view.children == first and view.preview_texts == [first[0].children[0]]


def test_the_fallback_is_used_when_no_preview_fits(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    for index in range(MAX_V2_TOTAL_COMPONENTS - 2):
        view.add_item(TextDisplay(str(index)))
    too_big: list[Container[Any]] = [Container(*(TextDisplay("x") for _ in range(4)))]

    view.add_items_top(too_big, too_big, fallback=lambda: Container(TextDisplay("Too large")))

    assert _texts(view)[0] == "Too large" and view.preview_texts == []


# ------------------------------------------------------------------ showing a screen


async def test_showing_a_screen_replaces_the_one_on_display_and_stops_it(session: ContainerBuilderSession) -> None:
    old, new = _Screen(session), _Screen(session)
    session.active_view = old
    interaction = make_interaction()

    await show(interaction, new)

    assert session.active_view is new and old.is_finished()
    interaction.response.edit_message.assert_awaited_once_with(view=new)
    assert new.message is interaction.original_response.return_value


async def test_showing_the_same_screen_again_does_not_stop_it(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    session.active_view = view

    track_active_view(view)

    assert not view.is_finished() and session.active_view is view


async def test_a_status_that_did_not_fit_is_sent_as_a_private_follow_up(session: ContainerBuilderSession) -> None:
    view = _Screen(session)
    view.overflow_notes = ["First", "Second"]
    interaction = make_interaction()

    await show(interaction, view)

    sent = [(call.args, call.kwargs) for call in interaction.followup.send.await_args_list]
    assert sent == [(("First",), {"ephemeral": True}), (("Second",), {"ephemeral": True})]
    assert view.overflow_notes == []  # nothing is sent twice


async def test_without_overflow_nothing_is_sent_as_a_follow_up(session: ContainerBuilderSession) -> None:
    interaction = make_interaction()

    await send_overflow_notes(interaction, _Screen(session))

    interaction.followup.send.assert_not_awaited()


# ------------------------------------------------------------------ the boxes of empty and summarized things


def test_an_empty_container_takes_its_own_colour(session: ContainerBuilderSession) -> None:
    box = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER, accent_colour=Colour.green())
    session.components.append(box)

    assert empty_node_container(session, box, "Empty").accent_colour == Colour.green()


def test_an_empty_child_takes_the_colour_of_its_parent(session: ContainerBuilderSession) -> None:
    gallery = ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY)
    session.components.append(
        ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER, accent_colour=Colour.orange(), children=[gallery])
    )

    assert empty_node_container(session, gallery, "Empty").accent_colour == Colour.orange()


def test_an_empty_component_in_the_message_is_blurple(session: ContainerBuilderSession) -> None:
    gallery = ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY)
    session.components.append(gallery)

    assert empty_node_container(session, gallery, "Empty").accent_colour == Colour.blurple()


def test_a_summary_stays_in_one_text_until_a_part_asks_for_a_divider() -> None:
    sections = [
        Section("1", "One", ["a"]),
        Section("2", "Two", ["b"], spaced=True),
        Section("3", "Three", ["c"], divided=True),
        Section("4", "Four", ["d"]),
    ]

    box = sections_container("Head", sections)

    kinds = [type(child) for child in box.children]
    assert kinds == [TextDisplay, Separator, TextDisplay]
    first, _, second = box.children
    assert text_of(first).startswith("Head\n\n") and "One" in text_of(first) and "Two" in text_of(first)
    assert "Three" in text_of(second) and "Four" in text_of(second)
    assert box.accent_colour == Colour.blurple()


def test_the_blank_lines_between_the_parts_can_be_left_out() -> None:
    sections = [Section("1", "One", ["a"]), Section("2", "Two", ["b"], spaced=True)]

    spaced = sections_container("Head", sections)
    plain = sections_container("Head", sections, spaced=False)

    assert len(text_of(spaced.children[0])) == len(text_of(plain.children[0])) + 1


# ------------------------------------------------------------------ controls


def test_a_dropdown_without_options_gets_a_placeholder_option() -> None:
    row: ActionRow[Any] = ActionRow()

    select = add_select(row, _noop, options=[], placeholder="Nothing")

    assert [option.value for option in select.options] == ["__none__"] and isinstance(select, Select)
    assert select.placeholder == "Nothing" and select in row.children

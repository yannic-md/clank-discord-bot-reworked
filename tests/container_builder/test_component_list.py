from typing import Any

import pytest
from discord.ui import Select

from features.misc.builder.container.modals.content import ContainerModal, SeparatorModal, TextDisplayModal
from features.misc.builder.container.modals.media import ThumbnailModal
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import kind_label, t, ts

# noinspection PyProtectedMember
from features.misc.builder.container.views.component_list import ComponentKindListView, _modal_for_kind
from features.misc.builder.container.views.gallery import MediaGalleryItemsView
from features.misc.builder.container.views.gui import MainView, MessageContentView
from features.misc.builder.container.views.move import MoveView
from features.misc.builder.container.views.order import ComponentOrderView
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    choose_value,
    click_button,
    find_button,
    shown_view,
    view_text,
)

TEXT, BOX, GALLERY, SEPARATOR = (
    ComponentKind.TEXT_DISPLAY,
    ComponentKind.CONTAINER,
    ComponentKind.MEDIA_GALLERY,
    ComponentKind.SEPARATOR,
)


def _node(session: ContainerBuilderSession, kind: ComponentKind, **fields: object) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=kind, **fields)  # type: ignore[arg-type]


def _text(session: ContainerBuilderSession, content: str) -> ComponentNode:
    return _node(session, TEXT, content=content)


def _list(
    session: ContainerBuilderSession, kind: ComponentKind, parent_id: int | None = None, **kw: str
) -> ComponentKindListView:
    return ComponentKindListView(session, kind=kind, parent_id=parent_id, **kw)


def _add_label(kind: ComponentKind) -> str:
    return t(LANGUAGE, "buttons.component_add", kind=kind_label(LANGUAGE, kind))


def _switch(view: ComponentKindListView) -> Select:
    return children_of(view, Select)[0]


# ------------------------------------------------------------------ what the screen shows


def test_without_a_component_the_screen_explains_the_kind(session: ContainerBuilderSession) -> None:
    session.components.clear()

    view = _list(session, SEPARATOR)

    assert kind_label(LANGUAGE, SEPARATOR) in view_text(view)
    switch = _switch(view)
    assert switch.disabled is True and switch.placeholder == t(
        LANGUAGE, "placeholders.switch_component_empty", kind=kind_label(LANGUAGE, SEPARATOR)
    )
    for label in (t(LANGUAGE, "buttons.edit"), t(LANGUAGE, "buttons.delete")):
        assert find_button(view, label).disabled is True


def test_a_component_without_visible_content_is_shown_as_an_empty_box(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX)]

    assert kind_label(LANGUAGE, BOX) in view_text(_list(session, BOX))


def test_a_container_offers_a_dropdown_for_what_it_holds(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX, children=[_text(session, "In")])]

    selects = children_of(_list(session, BOX), Select)

    assert len(selects) == 2 and [option.value for option in selects[1].options] == [
        "child_text_display",
        "child_media_gallery",
        "child_separator",
    ]


def test_a_preview_that_is_too_large_for_the_screen_is_replaced_by_a_note(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX, children=[_text(session, f"Line {n}") for n in range(30)])]

    view = _list(session, BOX)

    assert t(LANGUAGE, "info.preview_too_large", amount=31) in view_text(view)
    assert "Line 0" not in view_text(view)


def test_an_error_is_shown_on_the_screen(session: ContainerBuilderSession) -> None:
    assert "Oops" in view_text(_list(session, TEXT, error="Oops"))


# ------------------------------------------------------------------ going back


async def test_back_from_the_containers_leads_to_the_main_screen(session: ContainerBuilderSession) -> None:
    interaction = await click_button(_list(session, BOX), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MainView)


async def test_back_from_the_content_of_the_message_leads_to_its_screen(session: ContainerBuilderSession) -> None:
    interaction = await click_button(_list(session, TEXT), ts(LANGUAGE, "buttons.back"))

    assert isinstance(shown_view(interaction), MessageContentView)


async def test_back_from_the_content_of_a_container_leads_to_the_containers(session: ContainerBuilderSession) -> None:
    box = _node(session, BOX)
    session.components[:] = [box]

    interaction = await click_button(_list(session, TEXT, box.id), ts(LANGUAGE, "buttons.back"))

    shown = shown_view(interaction)
    assert isinstance(shown, ComponentKindListView) and shown.kind is BOX and shown.parent_id is None


# ------------------------------------------------------------------ adding


@pytest.mark.parametrize(("kind", "modal"), [(TEXT, TextDisplayModal), (BOX, ContainerModal), (SEPARATOR, SeparatorModal)])
async def test_adding_opens_the_modal_of_the_kind(
    session: ContainerBuilderSession, kind: ComponentKind, modal: type[Any]
) -> None:
    interaction = await click_button(_list(session, kind), _add_label(kind))

    opened: Any = interaction.response.send_modal.await_args_list[-1].args[0]
    assert type(opened) is modal and opened.node_id is None


async def test_a_new_media_gallery_is_created_at_once_and_opened(session: ContainerBuilderSession) -> None:
    session.components.clear()

    interaction = await click_button(_list(session, GALLERY), _add_label(GALLERY))

    (gallery,) = session.components
    assert gallery.kind is GALLERY and session.active_selection[(None, GALLERY)] == gallery.id
    shown = shown_view(interaction)
    assert isinstance(shown, MediaGalleryItemsView) and shown.node_id == gallery.id


async def test_a_full_message_takes_no_more_components(session: ContainerBuilderSession) -> None:
    session.components[:] = [_text(session, str(n)) for n in range(MAX_USER_COMPONENTS)]
    view = _list(session, TEXT)
    assert find_button(view, _add_label(TEXT)).disabled is True

    interaction = await click_button(view, _add_label(TEXT))

    assert t(LANGUAGE, "errors.component_limit", limit=MAX_USER_COMPONENTS) in view_text(shown_view(interaction))
    interaction.response.send_modal.assert_not_awaited()
    assert len(session.components) == MAX_USER_COMPONENTS


def test_only_the_kinds_with_a_modal_can_be_created_that_way(session: ContainerBuilderSession) -> None:
    with pytest.raises(ValueError, match="no modal"):
        _modal_for_kind(session, GALLERY, parent_id=None, node_id=None)


# ------------------------------------------------------------------ editing and removing


@pytest.mark.parametrize(("kind", "modal"), [(TEXT, TextDisplayModal), (BOX, ContainerModal), (SEPARATOR, SeparatorModal)])
async def test_editing_opens_the_modal_for_the_selected_component(
    session: ContainerBuilderSession, kind: ComponentKind, modal: type[Any]
) -> None:
    node = _node(session, kind, children=[_text(session, "In")] if kind is BOX else [])
    session.components[:] = [node]

    interaction = await click_button(_list(session, kind), t(LANGUAGE, "buttons.edit"))

    opened: Any = interaction.response.send_modal.await_args_list[-1].args[0]
    assert type(opened) is modal and opened.node_id == node.id


async def test_editing_a_media_gallery_opens_its_items(session: ContainerBuilderSession) -> None:
    gallery = _node(session, GALLERY, gallery_items=[GalleryItem(media_url="https://cdn.example/a.png")])
    session.components[:] = [gallery]

    interaction = await click_button(_list(session, GALLERY), t(LANGUAGE, "buttons.edit"))

    shown = shown_view(interaction)
    assert isinstance(shown, MediaGalleryItemsView) and shown.node_id == gallery.id


async def test_removing_deletes_the_selected_component_from_its_list(session: ContainerBuilderSession) -> None:
    first, second = _text(session, "One"), _text(session, "Two")
    box = _node(session, BOX, children=[first, second])
    session.components[:] = [box]
    session.active_selection[(box.id, TEXT)] = first.id

    interaction = await click_button(_list(session, TEXT, box.id), t(LANGUAGE, "buttons.delete"))

    assert box.children == [second]
    assert shown_view(interaction).parent_id == box.id


# ------------------------------------------------------------------ the thumbnail of a text


def test_a_text_without_a_thumbnail_can_get_one(session: ContainerBuilderSession) -> None:
    view = _list(session, TEXT)

    assert find_button(view, t(LANGUAGE, "buttons.thumbnail_create")).disabled is False


def test_a_text_with_a_thumbnail_can_change_it(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, TEXT, content="Hi", thumbnail_url="https://cdn.example/t.png")]

    view = _list(session, TEXT)

    assert find_button(view, t(LANGUAGE, "buttons.thumbnail_edit")).disabled is False


def test_a_text_with_a_button_next_to_it_cannot_get_a_thumbnail(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, TEXT, content="Hi", accessory_item_id=99)]

    assert find_button(_list(session, TEXT), t(LANGUAGE, "buttons.thumbnail_create")).disabled is True


def test_a_thumbnail_needs_room_for_two_more_components(session: ContainerBuilderSession) -> None:
    session.components[:] = [_text(session, str(n)) for n in range(MAX_USER_COMPONENTS - 1)]  # one component left

    assert find_button(_list(session, TEXT), t(LANGUAGE, "buttons.thumbnail_create")).disabled is True


async def test_the_thumbnail_button_opens_the_modal_of_the_selected_text(session: ContainerBuilderSession) -> None:
    node = session.components[0]

    interaction = await click_button(_list(session, TEXT), t(LANGUAGE, "buttons.thumbnail_create"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ThumbnailModal) and modal.node_id == node.id


def test_only_texts_have_a_thumbnail_button(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, SEPARATOR)]

    view = _list(session, SEPARATOR)

    labels = {getattr(child, "label", None) for child in view.walk_children()}
    assert t(LANGUAGE, "buttons.thumbnail_create") not in labels


# ------------------------------------------------------------------ choosing a component


async def test_another_component_is_chosen_with_the_dropdown(session: ContainerBuilderSession) -> None:
    second = _text(session, "Second")
    session.components.append(second)

    interaction = await choose_value(_switch(_list(session, TEXT)), str(second.id))

    assert session.active_selection[(None, TEXT)] == second.id
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_choosing_in_a_list_without_components_changes_nothing(session: ContainerBuilderSession) -> None:
    session.components.clear()

    interaction = await choose_value(_switch(_list(session, TEXT)), "__none__")

    interaction.response.edit_message.assert_not_awaited()


async def test_the_second_dropdown_of_a_container_opens_what_it_holds(session: ContainerBuilderSession) -> None:
    box = _node(session, BOX, children=[_text(session, "In")])
    session.components[:] = [box]
    (_, sub) = children_of(_list(session, BOX), Select)

    interaction = await choose_value(sub, "child_media_gallery")

    shown = shown_view(interaction)
    assert isinstance(shown, ComponentKindListView) and shown.kind is GALLERY and shown.parent_id == box.id


# ------------------------------------------------------------------ the order within the kind


def _three_texts(session: ContainerBuilderSession) -> tuple[ComponentNode, ...]:
    """A text, a separator, a text and another text, in this order."""
    a, sep, b, c = _text(session, "A"), _node(session, SEPARATOR), _text(session, "B"), _text(session, "C")
    session.components[:] = [a, sep, b, c]
    return a, sep, b, c


def test_the_first_of_its_kind_cannot_go_up_and_the_last_cannot_go_down(session: ContainerBuilderSession) -> None:
    a, _, _, c = _three_texts(session)
    up, down = ts(LANGUAGE, "buttons.up"), ts(LANGUAGE, "buttons.down")

    session.active_selection[(None, TEXT)] = a.id
    first = _list(session, TEXT)
    session.active_selection[(None, TEXT)] = c.id
    last = _list(session, TEXT)

    assert (find_button(first, up).disabled, find_button(first, down).disabled) == (True, False)
    assert (find_button(last, up).disabled, find_button(last, down).disabled) == (False, True)


async def test_a_component_goes_up_one_place_whatever_the_kind_of_its_neighbour(session: ContainerBuilderSession) -> None:
    a, sep, b, c = _three_texts(session)
    session.active_selection[(None, TEXT)] = b.id

    interaction = await click_button(_list(session, TEXT), ts(LANGUAGE, "buttons.up"))

    assert session.components == [a, b, sep, c]  # it traded places with the separator in front of it
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_a_component_goes_down_one_place_whatever_the_kind_of_its_neighbour(session: ContainerBuilderSession) -> None:
    a, sep, b, c = _three_texts(session)
    session.active_selection[(None, TEXT)] = a.id

    await click_button(_list(session, TEXT), ts(LANGUAGE, "buttons.down"))

    assert session.components == [sep, a, b, c]


async def test_the_content_of_the_message_is_moved_among_itself_and_the_containers_keep_their_place(
    session: ContainerBuilderSession,
) -> None:
    box = _node(session, BOX, children=[_text(session, "Inside")])
    first, second = _text(session, "First"), _text(session, "Second")
    session.components[:] = [first, box, second]
    session.active_selection[(None, TEXT)] = second.id

    view = _list(session, TEXT)
    assert find_button(view, ts(LANGUAGE, "buttons.down")).disabled is True  # the last of the content
    await click_button(view, ts(LANGUAGE, "buttons.up"))

    assert session.components == [second, box, first]  # (the container is no content: it is passed over)


async def test_a_component_of_a_container_moves_among_everything_the_container_holds(
    session: ContainerBuilderSession,
) -> None:
    above, line, below = _text(session, "Above"), _node(session, SEPARATOR), _text(session, "Below")
    box = _node(session, BOX, children=[above, line, below])
    session.components[:] = [box]
    session.active_selection[(box.id, SEPARATOR)] = line.id  # the only separator: it still has a place to go
    up, down = ts(LANGUAGE, "buttons.up"), ts(LANGUAGE, "buttons.down")

    view = _list(session, SEPARATOR, box.id)
    assert (find_button(view, up).disabled, find_button(view, down).disabled) == (False, False)

    moved = shown_view(await click_button(view, up))
    assert box.children == [line, above, below]
    assert (find_button(moved, up).disabled, find_button(moved, down).disabled) == (True, False)  # now it is the first

    moved = shown_view(await click_button(moved, down))
    moved = shown_view(await click_button(moved, down))
    assert box.children == [above, below, line]
    assert (find_button(moved, up).disabled, find_button(moved, down).disabled) == (False, True)  # and the last


async def test_the_containers_are_moved_among_themselves(session: ContainerBuilderSession) -> None:
    first, second = (
        _node(session, BOX, children=[_text(session, "One")]),
        _node(session, BOX, children=[_text(session, "Two")]),
    )
    session.components[:] = [first, second]
    session.active_selection[(None, BOX)] = second.id

    await click_button(_list(session, BOX), ts(LANGUAGE, "buttons.up"))

    assert session.components == [second, first]


# ------------------------------------------------------------------ moving and ordering what a container holds


async def test_the_move_button_opens_the_screen_to_move_the_component(session: ContainerBuilderSession) -> None:
    text = session.components[0]
    session.components.append(_node(session, BOX))

    view = _list(session, TEXT)
    interaction = await click_button(view, t(LANGUAGE, "buttons.move"))

    shown = shown_view(interaction)
    assert isinstance(shown, MoveView) and shown.node_id == text.id


def test_a_component_with_nowhere_to_go_cannot_be_moved(session: ContainerBuilderSession) -> None:
    assert find_button(_list(session, TEXT), t(LANGUAGE, "buttons.move")).disabled is True


def test_containers_cannot_be_moved_and_have_no_move_button(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX)]

    labels = {getattr(child, "label", None) for child in _list(session, BOX).walk_children()}

    assert t(LANGUAGE, "buttons.move") not in labels


def test_the_reordering_buttons_wait_for_a_component(session: ContainerBuilderSession) -> None:
    session.components.clear()

    labels = {getattr(child, "label", None) for child in _list(session, TEXT).walk_children()}

    assert ts(LANGUAGE, "buttons.up") not in labels


async def test_the_order_of_what_a_container_holds_is_changed_on_its_own_screen(session: ContainerBuilderSession) -> None:
    box = _node(session, BOX, children=[_text(session, "One"), _text(session, "Two")])
    session.components[:] = [box]

    view = _list(session, BOX)
    interaction = await click_button(view, t(LANGUAGE, "buttons.order_contents"))

    shown = shown_view(interaction)
    assert isinstance(shown, ComponentOrderView) and shown.parent_id == box.id


def test_a_container_with_less_than_two_children_has_nothing_to_order(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX, children=[_text(session, "One")])]

    assert find_button(_list(session, BOX), t(LANGUAGE, "buttons.order_contents")).disabled is True

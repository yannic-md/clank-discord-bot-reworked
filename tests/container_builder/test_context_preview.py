from discord.ui import Container, Select

from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import kind_empty_text, t, ts
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gallery import MediaGalleryItemsView
from features.misc.builder.container.views.order import ComponentOrderView
from tests.interactive.screen_support import LANGUAGE, children_of, choose_value, click_button, shown_view, view_text

TOO_MANY: int = 35
"""So many texts in a container are too much to preview next to the controls of any screen (and it costs one more of the 40
components of a message)."""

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


def _shown(view: ComponentKindListView | ComponentOrderView | MediaGalleryItemsView) -> list[str]:
    """The texts of the preview of a screen, in the order they are shown."""
    return [text.content for text in view.preview_texts]


def _box(session: ContainerBuilderSession, *children: ComponentNode) -> ComponentNode:
    box = _node(session, BOX, children=list(children))
    session.components[:] = [box]
    return box


def _list(session: ContainerBuilderSession, kind: ComponentKind, parent_id: int | None = None) -> ComponentKindListView:
    return ComponentKindListView(session, kind=kind, parent_id=parent_id)


# ------------------------------------------------------------------ the list of a kind


def test_a_component_of_a_container_is_previewed_with_the_whole_container(session: ContainerBuilderSession) -> None:
    separator = _node(session, SEPARATOR)
    box = _box(session, _text(session, "One"), separator, _text(session, "Two"))
    session.active_selection[(box.id, SEPARATOR)] = separator.id

    view = _list(session, SEPARATOR, box.id)

    preview = view.children[0]
    assert isinstance(preview, Container) and len(preview.children) == 3  # the texts and the separator between them
    assert _shown(view) == ["One", "Two"]


def test_a_kind_that_the_container_does_not_hold_yet_is_listed_with_the_container_in_view(
    session: ContainerBuilderSession,
) -> None:
    box = _box(session, _text(session, "One"), _text(session, "Two"))

    view = _list(session, SEPARATOR, box.id)

    assert _shown(view) == ["One", "Two"]
    assert t(LANGUAGE, "info.location.child_of", index=1) in view_text(view)  # (and the box that explains the screen)


async def test_moving_a_component_changes_the_order_in_the_preview(session: ContainerBuilderSession) -> None:
    first, second, third = _text(session, "A"), _text(session, "B"), _text(session, "C")
    box = _box(session, first, second, third)
    session.active_selection[(box.id, TEXT)] = second.id

    view = _list(session, TEXT, box.id)
    assert _shown(view) == ["A", "B", "C"]

    up = shown_view(await click_button(view, ts(LANGUAGE, "buttons.up")))
    assert _shown(up) == ["B", "A", "C"]

    down = shown_view(await click_button(up, ts(LANGUAGE, "buttons.down")))
    assert _shown(down) == ["A", "B", "C"]


async def test_choosing_another_component_keeps_the_whole_container_in_view(session: ContainerBuilderSession) -> None:
    box = _box(session, _text(session, "A"), _text(session, "B"))
    view = _list(session, TEXT, box.id)

    interaction = await choose_value(children_of(view, Select)[0], str(box.children[1].id))

    assert _shown(shown_view(interaction)) == ["A", "B"]


def test_the_components_of_the_message_are_previewed_together_without_the_containers(
    session: ContainerBuilderSession,
) -> None:
    intro, line = _text(session, "Intro"), _node(session, SEPARATOR)
    session.components[:] = [intro, _node(session, BOX, children=[_text(session, "Inside")]), line, _text(session, "Outro")]
    session.active_selection[(None, SEPARATOR)] = line.id

    view = _list(session, SEPARATOR)

    assert _shown(view) == ["Intro", "Outro"]


def test_a_container_is_previewed_on_its_own(session: ContainerBuilderSession) -> None:
    first = _node(session, BOX, children=[_text(session, "First")])
    second = _node(session, BOX, children=[_text(session, "Second")])
    session.components[:] = [first, second]
    session.active_selection[(None, BOX)] = second.id

    assert _shown(_list(session, BOX)) == ["Second"]


def test_what_is_still_empty_stays_out_of_the_preview_of_the_container(session: ContainerBuilderSession) -> None:
    empty = _node(session, GALLERY)
    box = _box(session, _text(session, "Kept"), empty)
    session.active_selection[(box.id, GALLERY)] = empty.id

    view = _list(session, GALLERY, box.id)

    assert _shown(view) == ["Kept"]  # the gallery is empty: Discord would refuse it
    assert kind_empty_text(LANGUAGE, GALLERY) in view_text(view)  # (the screen says so)
    view.to_components()


def test_a_container_that_is_too_large_next_to_the_controls_is_replaced_by_the_selected_component(
    session: ContainerBuilderSession,
) -> None:
    lines = [_text(session, f"Line {n}") for n in range(TOO_MANY)]
    box = _box(session, *lines)
    session.active_selection[(box.id, TEXT)] = lines[5].id

    view = _list(session, TEXT, box.id)

    assert _shown(view) == ["Line 5"]  # only what is selected still fits - in a container of its own


def test_a_container_that_is_too_large_and_nothing_to_select_has_a_note_only(session: ContainerBuilderSession) -> None:
    box = _box(session, *(_text(session, f"Line {n}") for n in range(TOO_MANY)))

    view = _list(session, SEPARATOR, box.id)

    assert _shown(view) == []
    assert t(LANGUAGE, "info.preview_too_large", amount=TOO_MANY + 1) in view_text(view)


# ------------------------------------------------------------------ the order


async def test_the_order_of_a_container_is_shown_and_follows_every_move(session: ContainerBuilderSession) -> None:
    first, second = _text(session, "A"), _text(session, "B")
    box = _box(session, first, second)
    session.active_selection[(box.id, None)] = second.id

    view = ComponentOrderView(session, parent_id=box.id)
    assert _shown(view) == ["A", "B"]

    moved = shown_view(await click_button(view, ts(LANGUAGE, "buttons.up")))
    assert _shown(moved) == ["B", "A"]


def test_the_order_of_the_content_of_the_message_shows_that_content(session: ContainerBuilderSession) -> None:
    session.components[:] = [
        _text(session, "Intro"),
        _node(session, BOX, children=[_text(session, "Inside")]),
        _text(session, "Outro"),
    ]

    view = ComponentOrderView(session, parent_id=None, content_only=True)

    assert _shown(view) == ["Intro", "Outro"]


def test_the_order_of_the_whole_message_shows_the_whole_message(session: ContainerBuilderSession) -> None:
    session.components[:] = [
        _text(session, "Intro"),
        _node(session, BOX, children=[_text(session, "Inside")]),
        _text(session, "Outro"),
    ]

    view = ComponentOrderView(session, parent_id=None)

    assert _shown(view) == ["Intro", "Inside", "Outro"]


def test_the_order_screen_has_no_preview_when_there_is_nothing_to_show(session: ContainerBuilderSession) -> None:
    session.components[:] = [_node(session, BOX)]

    assert _shown(ComponentOrderView(session, parent_id=session.components[0].id)) == []


def test_the_order_screen_has_a_note_when_the_preview_does_not_fit(session: ContainerBuilderSession) -> None:
    box = _box(session, *(_text(session, f"Line {n}") for n in range(TOO_MANY)))

    view = ComponentOrderView(session, parent_id=box.id)

    assert _shown(view) == []
    assert t(LANGUAGE, "info.preview_too_large", amount=TOO_MANY + 1) in view_text(view)


# ------------------------------------------------------------------ the media gallery


def _gallery(session: ContainerBuilderSession, *urls: str) -> ComponentNode:
    return _node(session, GALLERY, gallery_items=[GalleryItem(media_url=url) for url in urls])


def test_the_items_of_a_gallery_are_edited_with_the_whole_container_in_view(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, "https://example.com/a.png")
    box = _box(session, _text(session, "Before"), gallery, _text(session, "After"))

    view = MediaGalleryItemsView(session, node_id=gallery.id)

    preview = view.children[0]
    assert isinstance(preview, Container) and len(preview.children) == 3
    assert _shown(view) == ["Before", "After"]
    assert box.children[1] is gallery


def test_an_empty_gallery_is_explained_and_the_rest_of_the_container_stays_in_view(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session)
    _box(session, _text(session, "Before"), gallery)

    view = MediaGalleryItemsView(session, node_id=gallery.id)

    assert _shown(view) == ["Before"]
    view.to_components()


def test_a_gallery_at_the_top_is_edited_with_the_content_of_the_message_in_view(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, "https://example.com/a.png")
    session.components[:] = [_text(session, "Intro"), gallery]

    assert _shown(MediaGalleryItemsView(session, node_id=gallery.id)) == ["Intro"]


def test_a_gallery_alone_is_shown_when_its_container_does_not_fit(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, "https://example.com/a.png")
    _box(session, *(_text(session, f"Line {n}") for n in range(TOO_MANY)), gallery)

    view = MediaGalleryItemsView(session, node_id=gallery.id)

    first = view.children[0]
    assert isinstance(first, Container) and len(first.children) == 1  # the gallery, in a container of its own
    assert _shown(view) == []

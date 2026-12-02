from types import SimpleNamespace

import pytest
from discord import Colour
from discord.ui import ActionRow, Container, TextDisplay

from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.translations import kind_empty_text, t
from features.misc.builder.container.util.options import move_targets

# noinspection PyProtectedMember
from features.misc.builder.container.util.placement import _place, _real_row_label
from features.misc.builder.container.util.render import build_item, text_message_view
from features.misc.builder.container.util.tree import (
    component_media_urls,
    describe_location,
    find_node,
    is_empty_node,
    media_count,
    truncate_to_budget,
)
from features.misc.builder.container.validation import (
    contains_mass_mention,
    is_valid_media_attachment,
    missing_send_permissions,
)
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary
from tests.interactive.screen_support import LANGUAGE, container_session


def _text(session_or_id: object, content: str = "Text") -> ComponentNode:
    node_id = session_or_id if isinstance(session_or_id, int) else session_or_id.new_id()  # type: ignore[attr-defined]
    return ComponentNode(id=node_id, kind=ComponentKind.TEXT_DISPLAY, content=content)


def _box(session: object, *children: ComponentNode) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER, children=list(children))  # type: ignore[attr-defined]


# ------------------------------------------------------------------ the tree


def test_a_node_is_found_at_the_top_or_inside_a_container_and_otherwise_not() -> None:
    session = container_session()
    inner = _text(session, "Inner")
    box = _box(session, inner)
    session.components[:] = [box]

    assert find_node(session, box.id) is box and find_node(session, inner.id) is inner
    assert find_node(session, 999) is None


def test_the_place_of_a_component_is_the_main_message_or_a_numbered_container() -> None:
    session = container_session()
    first, second = _box(session), _box(session)
    session.components[:] = [_text(session), first, second]

    assert describe_location(session, None) == t(LANGUAGE, "info.location.main")
    assert describe_location(session, first.id) == t(LANGUAGE, "info.location.child_of", index=1)
    assert describe_location(session, second.id) == t(LANGUAGE, "info.location.child_of", index=2)  # texts do not count


def test_what_has_nothing_to_show_is_empty() -> None:
    session = container_session()
    empty_row = ComponentNode(id=1, kind=ComponentKind.ACTION_ROW)
    row = ComponentNode(id=2, kind=ComponentKind.ACTION_ROW, item_ids=[5])

    assert is_empty_node(empty_row) and not is_empty_node(row)
    assert is_empty_node(_box(session)) and is_empty_node(_box(session, empty_row)) and not is_empty_node(_box(session, row))
    assert is_empty_node(ComponentNode(id=3, kind=ComponentKind.MEDIA_GALLERY))
    assert not is_empty_node(_text(session)) and not is_empty_node(ComponentNode(id=4, kind=ComponentKind.SEPARATOR))


def test_a_container_that_only_partly_fits_the_budget_keeps_the_children_that_fit() -> None:
    session = container_session()
    box = _box(session, _text(session, "1"), _text(session, "2"), _text(session, "3"))
    after = _text(session, "after")

    kept = truncate_to_budget([box, after], 3)  # the container itself and two of its texts

    assert kept == [box] and [child.content for child in box.children] == ["1", "2"]


def test_a_node_that_does_not_fit_at_all_ends_the_list() -> None:
    session = container_session()
    first, second = _text(session, "1"), _text(session, "2")

    assert truncate_to_budget([first, second], 1) == [first]
    assert truncate_to_budget([first, second], 0) == []


def test_the_media_of_a_draft_are_listed_once_in_the_order_they_were_found() -> None:
    session = container_session()
    with_thumbnail = ComponentNode(
        id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="a", thumbnail_url="https://x/t.png"
    )
    gallery = ComponentNode(
        id=session.new_id(),
        kind=ComponentKind.MEDIA_GALLERY,
        gallery_items=[
            GalleryItem("https://x/1.png"),
            GalleryItem("https://x/t.png"),
            GalleryItem("attachment://local.png"),
        ],
    )
    inside = ComponentNode(
        id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="b", thumbnail_url="http://x/inner.png"
    )

    urls = component_media_urls([with_thumbnail, gallery, _box(session, inside), _text(session)])

    assert urls == ["https://x/t.png", "https://x/1.png", "http://x/inner.png"]  # no duplicates, nothing that is no link


def test_media_is_counted_over_galleries_thumbnails_and_what_is_inside_containers() -> None:
    session = container_session()
    with_thumbnail = ComponentNode(
        id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="a", thumbnail_url="https://x/t.png"
    )
    gallery = ComponentNode(
        id=session.new_id(),
        kind=ComponentKind.MEDIA_GALLERY,
        gallery_items=[GalleryItem("https://x/1.png"), GalleryItem("https://x/2.png")],
    )
    inside = ComponentNode(
        id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY, gallery_items=[GalleryItem("https://x/3.png")]
    )
    thumbnail_inside = ComponentNode(
        id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="b", thumbnail_url="https://x/4.png"
    )

    assert media_count([]) == 0 and media_count([_text(session)]) == 0
    assert media_count([with_thumbnail, gallery, _box(session, inside, thumbnail_inside), _text(session)]) == 1 + 2 + 1 + 1


# ------------------------------------------------------------------ rendering


def test_a_text_message_can_sit_in_a_coloured_container() -> None:
    plain = text_message_view("Hi")
    coloured = text_message_view("Hi", colour=Colour(0x5865F2))

    assert isinstance(plain.children[0], TextDisplay)
    box = coloured.children[0]
    assert isinstance(box, Container) and box.accent_colour == Colour(0x5865F2)


def test_a_button_that_is_not_in_the_library_is_left_out_of_what_is_built() -> None:
    library = InteractiveLibrary()
    row = ComponentNode(id=1, kind=ComponentKind.ACTION_ROW, item_ids=[404])
    text = ComponentNode(id=2, kind=ComponentKind.TEXT_DISPLAY, content="Text", accessory_item_id=404)

    built_row, built_text = build_item(row, library), build_item(text, library)

    assert isinstance(built_row, ActionRow) and built_row.children == []
    assert isinstance(built_text, TextDisplay)  # without its button it is a plain text again


# ------------------------------------------------------------------ placing buttons


def _draft(session: object) -> object:
    return session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")  # type: ignore[attr-defined]


def test_a_row_label_of_a_row_that_does_not_exist_is_empty() -> None:
    assert _real_row_label(container_session(), 404) == ""


@pytest.mark.parametrize("kind", ["nonsense", ""])
def test_an_unknown_kind_of_place_is_a_place_that_is_gone(kind: str) -> None:
    session = container_session()

    assert _place(session, _draft(session), kind, "1") == t(LANGUAGE, "errors.placement_target_gone")  # type: ignore[arg-type]


def test_a_new_row_in_a_container_that_does_not_exist_is_a_place_that_is_gone() -> None:
    session = container_session()

    assert _place(session, _draft(session), "new_row", "404") == t(LANGUAGE, "errors.placement_target_gone")  # type: ignore[arg-type]


def test_a_button_cannot_join_a_row_that_is_no_row() -> None:
    session = container_session()
    text = session.components[0]

    assert _place(session, _draft(session), "row", str(text.id)) == t(LANGUAGE, "errors.placement_target_gone")  # type: ignore[arg-type]
    assert _place(session, _draft(session), "row", "404") == t(LANGUAGE, "errors.placement_target_gone")  # type: ignore[arg-type]


# ------------------------------------------------------------------ moving components


def test_a_container_is_never_moved() -> None:
    session = container_session()
    box = _box(session)
    session.components.append(box)

    assert move_targets(session, box) == []


def test_a_component_can_be_moved_to_the_message_and_to_every_other_container() -> None:
    session = container_session()
    inner = _text(session, "Inner")
    here, there = _box(session, inner), _box(session)
    session.components[:] = [here, there]

    in_container = move_targets(session, inner)
    at_top = move_targets(session, _text(session, "Top"))

    assert [option.value for option in in_container] == ["root", str(there.id)]  # not the container it sits in
    assert [option.value for option in at_top] == [str(here.id), str(there.id)]  # it is in the message already


# ------------------------------------------------------------------ checks and texts


def test_a_mass_mention_is_found_inside_containers_too() -> None:
    session = container_session()
    session.components[:] = [_box(session, _text(session, "hello @everyone"))]

    assert contains_mass_mention(session.components) is True
    assert contains_mass_mention([_box(session, _text(session, "hello"))]) is False


@pytest.mark.parametrize(
    ("content_type", "filename", "expected"),
    [("image/png", "a.bin", True), ("video/mp4", "a.bin", True), (None, "a.MOV", True), ("text/plain", "a.txt", False)],
)
def test_an_attachment_is_media_by_its_type_or_its_name(content_type: str | None, filename: str, expected: bool) -> None:
    assert is_valid_media_attachment(SimpleNamespace(content_type=content_type, filename=filename)) is expected  # type: ignore[arg-type]


def test_the_permissions_the_member_lacks_are_listed() -> None:
    channel = SimpleNamespace(permissions_for=lambda member: SimpleNamespace(view_channel=True, send_messages=False))

    assert missing_send_permissions(channel, object()) == ["send_messages"]  # type: ignore[arg-type]


def test_only_containers_and_galleries_have_a_hint_for_when_they_are_empty() -> None:
    assert (
        kind_empty_text(LANGUAGE, ComponentKind.TEXT_DISPLAY) == ""
        and kind_empty_text(LANGUAGE, ComponentKind.SEPARATOR) == ""
    )
    assert (
        kind_empty_text(LANGUAGE, ComponentKind.CONTAINER) != ""
        and kind_empty_text(LANGUAGE, ComponentKind.MEDIA_GALLERY) != ""
    )


def test_a_selection_that_has_nothing_to_select_any_more_is_forgotten() -> None:
    session = container_session()
    key = (None, ComponentKind.TEXT_DISPLAY)
    session.active_selection[key] = 123

    assert session.remember_selection(key, []) is None
    assert key not in session.active_selection

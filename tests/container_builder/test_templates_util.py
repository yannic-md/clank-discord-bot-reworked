from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord import Colour, SeparatorSpacing

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TEXT_DISPLAY_LENGTH
from features.misc.builder.container.models import (
    MAX_USER_COMPONENTS,
    ComponentKind,
    ComponentNode,
    ContainerTemplate,
    GalleryItem,
)
from features.misc.builder.container.util import templates as template_util
from features.misc.builder.container.util.templates import (
    delete_user_template,
    load_user_templates,
    node_from_data,
    node_to_data,
    nodes_from_data,
    save_user_template,
)
from features.misc.builder.interactive.draft import (
    BUTTONS_PER_ROW,
    MAX_ITEMS_PER_MESSAGE,
    DraftKind,
    InteractiveLibrary,
    template_data,
)
from features.misc.builder.session import WebhookSender
from tests.interactive.screen_support import container_session


class _Context:
    """What rebuilding nodes needs from a session: ids, a library and a sender."""

    def __init__(self, *, webhook: WebhookSender | None = None) -> None:
        self.library = InteractiveLibrary()
        self.webhook = webhook or WebhookSender()
        self._next = 1

    def new_id(self) -> int:
        self._next += 1
        return self._next


def _link(library: InteractiveLibrary, label: str = "Docs") -> dict[str, object]:
    return template_data(library, library.new_draft(DraftKind.LINK, label=label, url="https://example.com"))


def _button(library: InteractiveLibrary, label: str = "Gamer") -> dict[str, object]:
    return template_data(library, library.new_draft(DraftKind.BUTTON, label=label))


def _select(library: InteractiveLibrary) -> dict[str, object]:
    return template_data(library, library.new_draft(DraftKind.SELECT))


def _rebuild(data: Any, context: _Context | None = None) -> tuple[list[ComponentNode], int, _Context]:
    context = context or _Context()
    nodes, dropped = nodes_from_data(context, data)
    return nodes, dropped, context


# ------------------------------------------------------------------ storing nodes


def test_every_kind_of_node_is_stored_with_what_belongs_to_it() -> None:
    library = InteractiveLibrary()
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    text = ComponentNode(
        id=1,
        kind=ComponentKind.TEXT_DISPLAY,
        content="Hi",
        thumbnail_url="https://x/t.png",
        thumbnail_description="d",
        thumbnail_spoiler=True,
    )
    text_with_button = ComponentNode(id=2, kind=ComponentKind.TEXT_DISPLAY, content="Read", accessory_item_id=link.id)
    text_with_missing_button = ComponentNode(id=3, kind=ComponentKind.TEXT_DISPLAY, content="Read", accessory_item_id=999)
    row = ComponentNode(id=4, kind=ComponentKind.ACTION_ROW, item_ids=[link.id, 999])
    gallery = ComponentNode(
        id=5, kind=ComponentKind.MEDIA_GALLERY, gallery_items=[GalleryItem("https://x/1.png", "d", True)]
    )
    separator = ComponentNode(id=6, kind=ComponentKind.SEPARATOR, visible=False, spacing=SeparatorSpacing.large)
    box = ComponentNode(id=7, kind=ComponentKind.CONTAINER, accent_colour=Colour(0x5865F2), spoiler=True, children=[text])
    plain_box = ComponentNode(id=8, kind=ComponentKind.CONTAINER)

    assert node_to_data(text, library) == {
        "kind": "text_display",
        "content": "Hi",
        "thumbnail_url": "https://x/t.png",
        "thumbnail_description": "d",
        "thumbnail_spoiler": True,
    }
    assert node_to_data(text_with_button, library)["button"] == template_data(library, link)
    assert "button" not in node_to_data(text_with_missing_button, library)
    assert len(node_to_data(row, library)["items"]) == 1  # type: ignore[arg-type]  # the button that is gone is left out
    assert node_to_data(gallery, library)["items"] == [{"media_url": "https://x/1.png", "description": "d", "spoiler": True}]
    assert node_to_data(separator, library) == {
        "kind": "separator",
        "visible": False,
        "spacing": SeparatorSpacing.large.value,
    }
    assert node_to_data(box, library)["accent_colour"] == 0x5865F2 and node_to_data(box, library)["spoiler"] is True
    assert node_to_data(plain_box, library)["accent_colour"] is None


def test_what_is_stored_comes_back_the_same() -> None:
    library = InteractiveLibrary()
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    nodes = [
        ComponentNode(
            id=1, kind=ComponentKind.TEXT_DISPLAY, content="Hi", thumbnail_url="https://x/t.png", thumbnail_description="d"
        ),
        ComponentNode(id=2, kind=ComponentKind.TEXT_DISPLAY, content="Read", accessory_item_id=link.id),
        ComponentNode(id=3, kind=ComponentKind.ACTION_ROW, item_ids=[link.id]),
        ComponentNode(id=4, kind=ComponentKind.MEDIA_GALLERY, gallery_items=[GalleryItem("https://x/1.png", "d", True)]),
        ComponentNode(id=5, kind=ComponentKind.SEPARATOR, visible=False, spacing=SeparatorSpacing.large),
        ComponentNode(
            id=6,
            kind=ComponentKind.CONTAINER,
            accent_colour=Colour(0x5865F2),
            spoiler=True,
            children=[ComponentNode(id=7, kind=ComponentKind.TEXT_DISPLAY, content="Inside")],
        ),
    ]

    rebuilt, dropped, context = _rebuild([node_to_data(node, library) for node in nodes])

    assert dropped == 0 and [node.kind for node in rebuilt] == [node.kind for node in nodes]
    thumbnail, accessory, row, gallery, separator, box = rebuilt
    assert (thumbnail.thumbnail_url, thumbnail.thumbnail_description, thumbnail.thumbnail_spoiler) == (
        "https://x/t.png",
        "d",
        False,
    )
    assert accessory.accessory_item_id is not None and context.library.get(accessory.accessory_item_id) is not None
    assert len(row.item_ids) == 1 and gallery.gallery_items == [GalleryItem("https://x/1.png", "d", True)]
    assert (separator.visible, separator.spacing) == (False, SeparatorSpacing.large)
    assert box.accent_colour == Colour(0x5865F2) and box.spoiler is True and [c.content for c in box.children] == ["Inside"]


# ------------------------------------------------------------------ rebuilding what cannot be trusted


@pytest.mark.parametrize("junk", [None, "text", 5, ["list"], {"kind": "nonsense"}, {"no": "kind"}])
def test_a_payload_that_is_no_component_is_dropped(junk: object) -> None:
    nodes, dropped, _ = _rebuild([junk])

    assert nodes == [] and dropped == 1


def test_a_text_without_text_is_dropped_and_a_long_one_is_cut() -> None:
    nodes, dropped, _ = _rebuild(
        [
            {"kind": "text_display", "content": ""},
            {"kind": "text_display", "content": "x" * (MAX_V2_TEXT_DISPLAY_LENGTH + 5)},
        ]
    )

    assert dropped == 1 and len(nodes[0].content) == MAX_V2_TEXT_DISPLAY_LENGTH


def test_a_container_inside_a_container_is_dropped() -> None:
    nodes, dropped, _ = _rebuild(
        [
            {
                "kind": "container",
                "children": [{"kind": "container", "children": []}, {"kind": "text_display", "content": "ok"}, 7],
            }
        ]
    )

    assert dropped == 2 and [child.content for child in nodes[0].children] == ["ok"]


@pytest.mark.parametrize("colour", [-1, 0x1000000, True, "red", None])
def test_a_colour_that_is_no_colour_is_ignored(colour: object) -> None:
    nodes, _, _ = _rebuild([{"kind": "container", "accent_colour": colour, "children": "not a list"}])

    assert nodes[0].accent_colour is None and nodes[0].children == []


def test_a_gallery_keeps_what_has_a_url_and_what_fits() -> None:
    items: list[object] = [{"media_url": "https://x/ok.png", "description": "d"}, {"media_url": ""}, "junk"]
    items += [{"media_url": f"https://x/{n}.png"} for n in range(MAX_V2_MEDIA_GALLERY_ITEMS)]

    nodes, dropped, _ = _rebuild([{"kind": "media_gallery", "items": items}])

    assert len(nodes[0].gallery_items) == MAX_V2_MEDIA_GALLERY_ITEMS and dropped == 2 + 1  # junk, empty, and one too many
    assert nodes[0].gallery_items[0].description == "d"


def test_a_gallery_without_a_list_of_items_is_empty() -> None:
    nodes, dropped, _ = _rebuild([{"kind": "media_gallery", "items": "junk"}])

    assert nodes[0].gallery_items == [] and dropped == 0


def test_a_separator_with_a_spacing_nobody_knows_gets_the_small_one() -> None:
    nodes, _, _ = _rebuild([{"kind": "separator", "spacing": 99, "visible": False}, {"kind": "separator"}])

    assert nodes[0].spacing is SeparatorSpacing.small and nodes[0].visible is False and nodes[1].visible is True


def test_a_text_with_a_button_next_to_it_can_only_have_a_button() -> None:
    library = InteractiveLibrary()

    nodes, dropped, context = _rebuild(
        [
            {"kind": "text_display", "content": "a", "button": _link(library)},
            {"kind": "text_display", "content": "b", "button": _select(library)},  # a dropdown cannot sit next to a text
            {"kind": "text_display", "content": "c", "button": {"kind": "nonsense"}},
        ]
    )

    assert [node.accessory_item_id is not None for node in nodes] == [True, False, False] and dropped == 2
    assert len(context.library.items) == 1  # the dropdown that was taken in was taken out again


def test_a_row_holds_the_buttons_that_fit_and_drops_the_others() -> None:
    library = InteractiveLibrary()
    stored = [_link(library, f"B{n}") for n in range(BUTTONS_PER_ROW + 2)]

    nodes, dropped, _ = _rebuild([{"kind": "action_row", "items": [*stored, {"kind": "nonsense"}]}])

    assert len(nodes[0].item_ids) == BUTTONS_PER_ROW and dropped == 3


def test_a_dropdown_does_not_share_its_row_with_buttons() -> None:
    library = InteractiveLibrary()

    nodes, dropped, _ = _rebuild([{"kind": "action_row", "items": [_link(library), _select(library)]}])

    assert len(nodes[0].item_ids) == 1 and dropped == 1


def test_a_row_without_a_list_of_buttons_is_empty() -> None:
    nodes, dropped, _ = _rebuild([{"kind": "action_row", "items": "junk"}])

    assert nodes[0].item_ids == [] and dropped == 0


def test_buttons_that_run_actions_are_left_out_while_a_custom_sender_is_set() -> None:
    library = InteractiveLibrary()
    stored = [_link(library), _button(library)]

    nodes, dropped, context = _rebuild(
        [{"kind": "action_row", "items": stored}], _Context(webhook=WebhookSender(username="Name"))
    )

    assert len(nodes[0].item_ids) == 1 and dropped == 1 and len(context.library.items) == 1


def test_nothing_is_added_to_a_library_that_is_full() -> None:
    context = _Context()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        context.library.new_draft(DraftKind.LINK, label=f"L{number}", url="https://example.com")

    nodes, dropped, _ = _rebuild([{"kind": "action_row", "items": [_link(InteractiveLibrary())]}], context)

    assert nodes[0].item_ids == [] and dropped == 1


def test_a_payload_beyond_the_budget_is_cut_down_and_the_buttons_that_were_cut_are_forgotten() -> None:
    library = InteractiveLibrary()
    filler = [{"kind": "separator"} for _ in range(MAX_USER_COMPONENTS)]
    stored = [*filler, {"kind": "action_row", "items": [_link(library)]}]  # the row does not fit any more

    nodes, _, context = _rebuild(stored)

    assert len(nodes) == MAX_USER_COMPONENTS and all(node.kind is ComponentKind.SEPARATOR for node in nodes)
    assert context.library.items == {}


def test_a_node_is_rebuilt_on_its_own_too() -> None:
    node, dropped = node_from_data(_Context(), {"kind": "separator"}, nested=True)

    assert node is not None and dropped == 0


# ------------------------------------------------------------------ the stored templates of a user


async def test_the_templates_of_a_user_are_listed_stored_and_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = SimpleNamespace(
        list_user_templates=AsyncMock(
            return_value=[SimpleNamespace(name="Rules", icon="📜", components_data=[{"kind": "separator"}])]
        ),
        upsert_user_template=AsyncMock(),
        delete_user_template=AsyncMock(),
    )
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(template_util, "template_repo", repo)

    assert await load_user_templates(7) == [ContainerTemplate("Rules", "📜", [{"kind": "separator"}])]
    await save_user_template(7, ContainerTemplate("Rules", "📜", [{"kind": "separator"}]))
    await delete_user_template(7, "Rules")

    repo.upsert_user_template.assert_awaited_once_with(
        user_id=7, name="Rules", icon="📜", components_data=[{"kind": "separator"}]
    )
    repo.delete_user_template.assert_awaited_once_with(7, "Rules")


def test_the_session_of_the_builder_can_rebuild_nodes_itself() -> None:
    session = container_session()

    nodes, dropped = nodes_from_data(session, [{"kind": "separator"}])

    assert len(nodes) == 1 and dropped == 0

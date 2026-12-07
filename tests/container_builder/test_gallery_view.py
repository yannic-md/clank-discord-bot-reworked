from discord.ui import Select

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_MEDIA_ITEMS
from features.misc.builder.container.modals.media import MediaGalleryItemModal
from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gallery import MediaGalleryItemsView
from tests.interactive.screen_support import (
    LANGUAGE,
    children_of,
    choose_value,
    click_button,
    find_button,
    shown_view,
    view_text,
)


def _gallery(session: ContainerBuilderSession, count: int, *, inside: ComponentNode | None = None) -> ComponentNode:
    """A media gallery of `count` items (in the message, or inside `inside`)."""
    items = [
        GalleryItem(media_url=f"https://cdn.example/{number}.png", description=f"Pic {number}") for number in range(count)
    ]
    gallery = ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY, gallery_items=items)
    if inside is None:
        session.components[:] = [gallery]
    else:
        inside.children.append(gallery)
    return gallery


def _selected(view: MediaGalleryItemsView) -> int | None:
    """The index of the item the screen has selected."""
    (select,) = children_of(view, Select)
    return next((int(option.value) for option in select.options if option.default), None)


def _label(key: str) -> str:
    return t(LANGUAGE, key)


# ------------------------------------------------------------------ what the screen shows


def test_a_gallery_without_items_shows_what_it_still_needs(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 0)
    view = MediaGalleryItemsView(session, node_id=gallery.id)
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == _label("placeholders.switch_item_empty")
    assert find_button(view, _label("buttons.edit")).disabled and find_button(view, _label("buttons.delete")).disabled
    assert not any(getattr(child, "label", None) == ts(LANGUAGE, "buttons.up") for child in view.walk_children())
    assert "🖼️" in view_text(view)


def test_the_first_item_is_selected_unless_another_is_asked_for(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)

    assert _selected(MediaGalleryItemsView(session, node_id=gallery.id)) == 0
    assert _selected(MediaGalleryItemsView(session, node_id=gallery.id, active_index=2)) == 2
    assert _selected(MediaGalleryItemsView(session, node_id=gallery.id, active_index=9)) == 0  # there is no such item


def test_the_dropdown_names_the_items_by_number_and_description(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 2)
    gallery.gallery_items[1].description = None
    (select,) = children_of(MediaGalleryItemsView(session, node_id=gallery.id), Select)

    assert [option.label for option in select.options] == [
        t(LANGUAGE, "placeholders.item_option", number=1, description="Pic 0"),
        t(LANGUAGE, "placeholders.item_option", number=2, description=t(LANGUAGE, "placeholders.item_no_description")),
    ]


def test_an_error_is_shown_on_the_screen(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 1)

    assert "Oops" in view_text(MediaGalleryItemsView(session, node_id=gallery.id, error="Oops"))


def test_up_and_down_end_at_the_first_and_the_last_item(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    up, down = ts(LANGUAGE, "buttons.up"), ts(LANGUAGE, "buttons.down")

    first = MediaGalleryItemsView(session, node_id=gallery.id, active_index=0)
    middle = MediaGalleryItemsView(session, node_id=gallery.id, active_index=1)
    last = MediaGalleryItemsView(session, node_id=gallery.id, active_index=2)

    assert (find_button(first, up).disabled, find_button(first, down).disabled) == (True, False)
    assert (find_button(middle, up).disabled, find_button(middle, down).disabled) == (False, False)
    assert (find_button(last, up).disabled, find_button(last, down).disabled) == (False, True)


# ------------------------------------------------------------------ going back


async def test_back_leads_to_the_list_of_galleries_in_the_message(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 1)

    interaction = await click_button(MediaGalleryItemsView(session, node_id=gallery.id), ts(LANGUAGE, "buttons.back"))

    shown = shown_view(interaction)
    assert isinstance(shown, ComponentKindListView) and shown.kind is ComponentKind.MEDIA_GALLERY and shown.parent_id is None


async def test_back_leads_to_the_list_of_the_container_the_gallery_sits_in(session: ContainerBuilderSession) -> None:
    box = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER)
    session.components[:] = [box]
    gallery = _gallery(session, 1, inside=box)

    interaction = await click_button(MediaGalleryItemsView(session, node_id=gallery.id), ts(LANGUAGE, "buttons.back"))

    assert shown_view(interaction).parent_id == box.id


# ------------------------------------------------------------------ adding, editing, removing


async def test_adding_opens_the_modal_for_a_new_item(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 1)

    interaction = await click_button(MediaGalleryItemsView(session, node_id=gallery.id), _label("buttons.item_add"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, MediaGalleryItemModal) and (modal.node_id, modal.item_index) == (gallery.id, None)


async def test_a_full_gallery_takes_no_more_items(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, MAX_V2_MEDIA_GALLERY_ITEMS)
    view = MediaGalleryItemsView(session, node_id=gallery.id, active_index=4)
    assert find_button(view, _label("buttons.item_add")).disabled is True

    interaction = await click_button(view, _label("buttons.item_add"))

    shown = shown_view(interaction)
    assert isinstance(shown, MediaGalleryItemsView) and _selected(shown) == 4
    assert t(LANGUAGE, "errors.gallery_max_items", max=MAX_V2_MEDIA_GALLERY_ITEMS) in view_text(shown)
    interaction.response.send_modal.assert_not_awaited()


async def test_a_message_with_the_most_media_takes_no_more_items(session: ContainerBuilderSession) -> None:
    for number in range(MAX_V2_TOTAL_MEDIA_ITEMS // MAX_V2_MEDIA_GALLERY_ITEMS):
        pictures = [GalleryItem(f"https://x/{number}-{n}.png") for n in range(MAX_V2_MEDIA_GALLERY_ITEMS)]
        session.components.append(
            ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY, gallery_items=pictures)
        )
    empty = ComponentNode(id=session.new_id(), kind=ComponentKind.MEDIA_GALLERY)
    session.components.append(empty)
    view = MediaGalleryItemsView(session, node_id=empty.id)
    assert find_button(view, _label("buttons.item_add")).disabled is False  # this gallery has room, the message has not

    interaction = await click_button(view, _label("buttons.item_add"))

    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))
    interaction.response.send_modal.assert_not_awaited()


async def test_editing_opens_the_modal_for_the_selected_item(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    view = MediaGalleryItemsView(session, node_id=gallery.id, active_index=2)

    interaction = await click_button(view, _label("buttons.edit"))

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, MediaGalleryItemModal) and modal.item_index == 2


async def test_removing_deletes_the_selected_item(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    view = MediaGalleryItemsView(session, node_id=gallery.id, active_index=1)

    interaction = await click_button(view, _label("buttons.delete"))

    assert [item.description for item in gallery.gallery_items] == ["Pic 0", "Pic 2"]
    assert isinstance(shown_view(interaction), MediaGalleryItemsView)


# ------------------------------------------------------------------ choosing and ordering


async def test_another_item_is_chosen_with_the_dropdown(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    (select,) = children_of(MediaGalleryItemsView(session, node_id=gallery.id), Select)

    interaction = await choose_value(select, "2")

    assert _selected(shown_view(interaction)) == 2


async def test_choosing_in_a_gallery_without_items_changes_nothing(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 0)
    (select,) = children_of(MediaGalleryItemsView(session, node_id=gallery.id), Select)

    interaction = await choose_value(select, "__none__")

    interaction.response.edit_message.assert_not_awaited()


async def test_an_item_moves_up_and_the_screen_follows_it(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    view = MediaGalleryItemsView(session, node_id=gallery.id, active_index=1)

    interaction = await click_button(view, ts(LANGUAGE, "buttons.up"))

    assert [item.description for item in gallery.gallery_items] == ["Pic 1", "Pic 0", "Pic 2"]
    assert _selected(shown_view(interaction)) == 0


async def test_an_item_moves_down_and_the_screen_follows_it(session: ContainerBuilderSession) -> None:
    gallery = _gallery(session, 3)
    view = MediaGalleryItemsView(session, node_id=gallery.id, active_index=1)

    interaction = await click_button(view, ts(LANGUAGE, "buttons.down"))

    assert [item.description for item in gallery.gallery_items] == ["Pic 0", "Pic 2", "Pic 1"]
    assert _selected(shown_view(interaction)) == 2

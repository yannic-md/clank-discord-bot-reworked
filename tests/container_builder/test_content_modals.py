from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, HTTPException, SeparatorSpacing, TextStyle

from core.discord_api.limits import MAX_V2_MEDIA_GALLERY_ITEMS, MAX_V2_TOTAL_MEDIA_ITEMS, MAX_V2_TOTAL_TEXT_LENGTH
from features.misc.builder.container.modals.content import ContainerModal, SeparatorModal, TextDisplayModal
from features.misc.builder.container.modals.fields import spoiler_group, spoiler_label
from features.misc.builder.container.modals.media import MediaGalleryItemModal, ThumbnailModal
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gallery import MediaGalleryItemsView
from features.misc.builder.media_check import MediaCheckError, MediaHead
from tests.interactive.screen_support import LANGUAGE, container_session, make_interaction, shown_view, view_text
from tests.media_support import DOCUMENT, PNG, an_upload, discord_refusal


def _session() -> ContainerBuilderSession:
    """A session with no component: a new one is seeded with a text, and these tests start from nothing."""
    session = container_session()
    session.components.clear()
    return session


def _add(session: ContainerBuilderSession, kind: ComponentKind, **fields: object) -> ComponentNode:
    node = ComponentNode(id=session.new_id(), kind=kind, **fields)  # type: ignore[arg-type]
    session.components.append(node)
    return node


def _fill(session: ContainerBuilderSession, count: int) -> None:
    """Use up `count` of the components the message may have."""
    for _ in range(count):
        _add(session, ComponentKind.SEPARATOR)


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _upload(
    *, filename: str = "image.png", content_type: str | None = "image/png", url: str = "https://x/a.png"
) -> MagicMock:
    return an_upload(filename=filename, content_type=content_type, url=url)


def _problem(key: str, where: str = "", **variables: object) -> str:
    """The text of the problem `key` of the picture check, in the language of the tests."""
    return MediaCheckError(key, **variables).located(where).text(LANGUAGE)


# ------------------------------------------------------------------ the question about a spoiler


def test_the_spoiler_question_offers_no_and_yes_and_starts_with_the_choice_made() -> None:
    assert [(o.value, o.default) for o in spoiler_group(LANGUAGE).options] == [("no", True), ("yes", False)]
    assert [(o.value, o.default) for o in spoiler_group(LANGUAGE, spoiler=True).options] == [("no", False), ("yes", True)]
    assert spoiler_label(LANGUAGE, spoiler_group(LANGUAGE)).text == t(LANGUAGE, "modals.spoiler.question")


# ------------------------------------------------------------------ text displays


async def test_a_new_text_is_added_to_the_message_and_selected() -> None:
    session, interaction = _session(), make_interaction()
    modal = TextDisplayModal(session, parent_id=None, node_id=None)
    assert modal.content_input.default is None
    modal.content_input = _answer("Hello")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    (node,) = session.components
    assert node.kind is ComponentKind.TEXT_DISPLAY and node.content == "Hello"
    assert session.active_selection[(None, ComponentKind.TEXT_DISPLAY)] == node.id
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_a_new_text_can_go_into_a_container() -> None:
    session, interaction = _session(), make_interaction()
    box = _add(session, ComponentKind.CONTAINER)
    modal = TextDisplayModal(session, parent_id=box.id, node_id=None)
    modal.content_input = _answer("Inside")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert [child.content for child in box.children] == ["Inside"] and len(session.components) == 1
    assert session.active_selection[(box.id, ComponentKind.TEXT_DISPLAY)] == box.children[0].id


async def test_a_text_that_exists_is_changed_and_offered_for_editing() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Old")
    modal = TextDisplayModal(session, parent_id=None, node_id=node.id)
    assert modal.content_input.default == "Old"
    modal.content_input = _answer("New")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert node.content == "New" and len(session.components) == 1


async def test_a_text_that_would_take_the_message_over_the_text_limit_is_refused() -> None:
    session, interaction = _session(), make_interaction()
    _add(session, ComponentKind.TEXT_DISPLAY, content="x" * (MAX_V2_TOTAL_TEXT_LENGTH - 10))
    modal = TextDisplayModal(session, parent_id=None, node_id=None)
    modal.content_input = _answer("y" * 11)  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert len(session.components) == 1  # nothing was added
    assert t(LANGUAGE, "errors.total_text", max=MAX_V2_TOTAL_TEXT_LENGTH) in view_text(shown_view(interaction))


async def test_the_old_text_does_not_count_when_a_text_is_replaced() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="x" * MAX_V2_TOTAL_TEXT_LENGTH)
    modal = TextDisplayModal(session, parent_id=None, node_id=node.id)
    modal.content_input = _answer("z" * MAX_V2_TOTAL_TEXT_LENGTH)  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert node.content == "z" * MAX_V2_TOTAL_TEXT_LENGTH


# ------------------------------------------------------------------ containers


async def test_a_new_container_gets_its_colour_and_spoiler_flag() -> None:
    session, interaction = _session(), make_interaction()
    modal = ContainerModal(session, node_id=None)
    assert modal.colour_input.default is None
    modal.colour_input, modal.spoiler_input = _answer(" #5865F2 "), _answer("yes")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    (node,) = session.components
    assert node.kind is ComponentKind.CONTAINER and node.accent_colour == Colour(0x5865F2) and node.spoiler is True
    assert session.active_selection[(None, ComponentKind.CONTAINER)] == node.id
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_a_container_needs_no_colour() -> None:
    session, interaction = _session(), make_interaction()
    modal = ContainerModal(session, node_id=None)
    modal.colour_input, modal.spoiler_input = _answer("   "), _answer("no")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert session.components[0].accent_colour is None and session.components[0].spoiler is False


async def test_a_container_that_exists_is_changed_and_its_colour_is_offered_again() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.CONTAINER, accent_colour=Colour(0xFF0000), spoiler=True)
    modal = ContainerModal(session, node_id=node.id)
    assert modal.colour_input.default == str(Colour(0xFF0000))
    assert [o.default for o in modal.spoiler_input.options] == [False, True]
    modal.colour_input, modal.spoiler_input = _answer("00FF00"), _answer("no")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert node.accent_colour == Colour(0x00FF00) and node.spoiler is False and len(session.components) == 1


async def test_a_colour_that_is_no_colour_is_refused() -> None:
    session, interaction = _session(), make_interaction()
    modal = ContainerModal(session, node_id=None)
    modal.colour_input, modal.spoiler_input = _answer("not a colour"), _answer("no")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert session.components == []
    assert ts(LANGUAGE, "errors.invalid_color") in view_text(shown_view(interaction))


async def test_a_container_is_refused_when_the_message_is_full() -> None:
    session, interaction = _session(), make_interaction()
    _fill(session, MAX_USER_COMPONENTS)
    modal = ContainerModal(session, node_id=None)
    modal.colour_input, modal.spoiler_input = _answer(""), _answer("no")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert len(session.components) == MAX_USER_COMPONENTS
    assert t(LANGUAGE, "errors.component_limit", limit=MAX_USER_COMPONENTS) in view_text(shown_view(interaction))


# ------------------------------------------------------------------ separators


async def test_a_new_separator_gets_its_look_and_goes_where_it_was_asked_for() -> None:
    session, interaction = _session(), make_interaction()
    box = _add(session, ComponentKind.CONTAINER)
    modal = SeparatorModal(session, parent_id=box.id, node_id=None)
    assert [o.default for o in modal.visible_input.options] == [True, False]
    assert [o.default for o in modal.spacing_input.options] == [True, False]
    modal.visible_input, modal.spacing_input = _answer("no"), _answer("large")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    (separator,) = box.children
    assert separator.visible is False and separator.spacing is SeparatorSpacing.large
    assert session.active_selection[(box.id, ComponentKind.SEPARATOR)] == separator.id


async def test_a_separator_that_exists_is_changed_and_its_look_is_offered_again() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.SEPARATOR, visible=False, spacing=SeparatorSpacing.large)
    modal = SeparatorModal(session, parent_id=None, node_id=node.id)
    assert [o.default for o in modal.visible_input.options] == [False, True]
    assert [o.default for o in modal.spacing_input.options] == [False, True]
    modal.visible_input, modal.spacing_input = _answer("yes"), _answer("small")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert node.visible is True and node.spacing is SeparatorSpacing.small and len(session.components) == 1


async def test_a_separator_is_refused_when_the_message_is_full() -> None:
    session, interaction = _session(), make_interaction()
    _fill(session, MAX_USER_COMPONENTS)
    modal = SeparatorModal(session, parent_id=None, node_id=None)
    modal.visible_input, modal.spacing_input = _answer("yes"), _answer("small")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert len(session.components) == MAX_USER_COMPONENTS
    assert t(LANGUAGE, "errors.component_limit", limit=MAX_USER_COMPONENTS) in view_text(shown_view(interaction))


# ------------------------------------------------------------------ thumbnails


def _thumbnail_modal(
    session: ContainerBuilderSession,
    node: ComponentNode,
    *uploads: MagicMock,
    link: str = "",
    description: str = "",
    spoiler: str = "no",
) -> ThumbnailModal:
    modal = ThumbnailModal(session, node_id=node.id)
    modal.media_input = SimpleNamespace(values=list(uploads))  # type: ignore[assignment]
    modal.link_input = _answer(link)  # type: ignore[assignment]
    modal.description_input, modal.spoiler_input = _answer(description), _answer(spoiler)  # type: ignore[assignment]
    return modal


async def test_an_image_becomes_the_thumbnail_of_the_text() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")
    modal = ThumbnailModal(session, node_id=node.id)
    assert (modal.media_input.min_values, modal.media_input.required) == (0, False)  # (an upload or a link is enough)
    modal = _thumbnail_modal(session, node, _upload(), description="  A cat  ", spoiler="yes")

    await modal.on_submit(interaction)

    assert (node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler) == ("https://x/a.png", "A cat", True)
    assert session.active_selection[(None, ComponentKind.TEXT_DISPLAY)] == node.id
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_a_thumbnail_without_a_description_has_none() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, _upload()).on_submit(interaction)

    assert node.thumbnail_description is None


async def test_the_thumbnail_of_a_text_in_a_container_is_selected_in_that_container() -> None:
    session, interaction = _session(), make_interaction()
    text = ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content="Text")
    box = _add(session, ComponentKind.CONTAINER, children=[text])

    await _thumbnail_modal(session, text, _upload()).on_submit(interaction)

    assert session.active_selection[(box.id, ComponentKind.TEXT_DISPLAY)] == text.id


async def test_a_text_without_a_thumbnail_cannot_be_saved_without_an_image() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node).on_submit(interaction)

    assert node.thumbnail_url is None
    assert t(LANGUAGE, "errors.thumbnail_no_image") in view_text(shown_view(interaction))


@pytest.mark.parametrize(("description", "spoiler"), [("A cat", "no"), ("", "yes")])
async def test_a_description_or_spoiler_needs_an_image_to_belong_to(description: str, spoiler: str) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text", thumbnail_url="https://x/old.png")

    await _thumbnail_modal(session, node, description=description, spoiler=spoiler).on_submit(interaction)

    assert node.thumbnail_url == "https://x/old.png"
    assert t(LANGUAGE, "errors.thumbnail_needs_image") in view_text(shown_view(interaction))


async def test_saving_without_an_image_removes_the_thumbnail_that_exists() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(
        session,
        ComponentKind.TEXT_DISPLAY,
        content="Text",
        thumbnail_url="https://x/old.png",
        thumbnail_description="d",
        thumbnail_spoiler=True,
    )

    await _thumbnail_modal(session, node).on_submit(interaction)

    assert (node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler) == (None, None, False)


async def test_a_file_that_is_no_image_is_refused() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, _upload(filename="notes.txt", content_type="text/plain")).on_submit(interaction)

    assert node.thumbnail_url is None
    assert _problem("not_image") in view_text(shown_view(interaction))


async def test_a_thumbnail_needs_two_free_components_unless_the_text_has_one_already() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")
    _fill(session, MAX_USER_COMPONENTS - 2)  # the text itself and one more fill the message up to one short

    await _thumbnail_modal(session, node, _upload()).on_submit(interaction)

    assert node.thumbnail_url is None
    assert t(LANGUAGE, "errors.component_limit", limit=MAX_USER_COMPONENTS) in view_text(shown_view(interaction))


async def test_a_text_that_has_a_thumbnail_can_have_another_one_when_the_message_is_full() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text", thumbnail_url="https://x/old.png")
    _fill(session, MAX_USER_COMPONENTS)

    await _thumbnail_modal(session, node, _upload(url="https://x/new.png")).on_submit(interaction)

    assert node.thumbnail_url == "https://x/new.png"


# ------------------------------------------------------------------ galleries


def _gallery(session: ContainerBuilderSession, *items: GalleryItem) -> ComponentNode:
    return _add(session, ComponentKind.MEDIA_GALLERY, gallery_items=list(items))


def _gallery_modal(
    session: ContainerBuilderSession,
    node: ComponentNode,
    *uploads: MagicMock,
    links: str = "",
    index: int | None = None,
    description: str = "",
    spoiler: str = "no",
) -> MediaGalleryItemModal:
    modal = MediaGalleryItemModal(session, node_id=node.id, item_index=index)
    modal.media_input = SimpleNamespace(values=list(uploads))  # type: ignore[assignment]
    modal.link_input = _answer(links)  # type: ignore[assignment]
    modal.description_input, modal.spoiler_input = _answer(description), _answer(spoiler)  # type: ignore[assignment]
    return modal


def test_a_gallery_takes_as_many_files_at_once_as_it_has_free_slots() -> None:
    session = _session()
    node = _gallery(session, GalleryItem("https://x/1.png"), GalleryItem("https://x/2.png"))

    adding = MediaGalleryItemModal(session, node_id=node.id, item_index=None)
    editing = MediaGalleryItemModal(session, node_id=node.id, item_index=1)

    assert adding.media_input.max_values == MAX_V2_MEDIA_GALLERY_ITEMS - 2 and adding.media_input.min_values == 0
    assert adding.link_input.style == TextStyle.paragraph
    assert editing.media_input.max_values == 1 and editing.media_input.min_values == 0
    assert editing.link_input.style == TextStyle.short
    assert editing.description_input.default is None


def test_a_full_gallery_still_asks_for_one_file() -> None:
    session = _session()
    node = _gallery(session, *[GalleryItem(f"https://x/{n}.png") for n in range(MAX_V2_MEDIA_GALLERY_ITEMS)])

    assert MediaGalleryItemModal(session, node_id=node.id, item_index=None).media_input.max_values == 1


def test_an_item_that_is_edited_starts_with_its_description_and_spoiler_choice() -> None:
    session = _session()
    node = _gallery(session, GalleryItem("https://x/1.png", description="A cat", spoiler=True))

    modal = MediaGalleryItemModal(session, node_id=node.id, item_index=0)

    assert modal.description_input.default == "A cat" and [o.default for o in modal.spoiler_input.options] == [False, True]


async def test_uploaded_files_become_new_items_and_the_first_of_them_is_selected() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/old.png"))
    modal = _gallery_modal(
        session,
        node,
        _upload(url="https://x/a.png"),
        _upload(url="https://x/b.mp4", filename="b.mp4", content_type="video/mp4"),
        description="Two",
        spoiler="yes",
    )

    await modal.on_submit(interaction)

    assert [(i.media_url, i.description, i.spoiler) for i in node.gallery_items] == [
        ("https://x/old.png", None, False),
        ("https://x/a.png", "Two", True),
        ("https://x/b.mp4", "Two", True),
    ]
    view = shown_view(interaction)
    assert isinstance(view, MediaGalleryItemsView)


async def test_a_file_that_is_neither_image_nor_video_spoils_the_whole_upload() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session)
    modal = _gallery_modal(session, node, _upload(), _upload(filename="notes.txt", content_type="text/plain"))

    await modal.on_submit(interaction)

    assert node.gallery_items == []  # nothing half-filled
    assert _problem("not_media", "#2") in view_text(shown_view(interaction))


async def test_adding_needs_at_least_one_file() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session)

    await _gallery_modal(session, node).on_submit(interaction)

    assert node.gallery_items == []
    assert t(LANGUAGE, "errors.gallery_no_file") in view_text(shown_view(interaction))


async def test_more_files_than_the_gallery_holds_are_refused() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, *[GalleryItem(f"https://x/{n}.png") for n in range(MAX_V2_MEDIA_GALLERY_ITEMS - 1)])

    await _gallery_modal(session, node, _upload(), _upload()).on_submit(interaction)

    assert len(node.gallery_items) == MAX_V2_MEDIA_GALLERY_ITEMS - 1
    assert t(LANGUAGE, "errors.gallery_max_items", max=MAX_V2_MEDIA_GALLERY_ITEMS) in view_text(shown_view(interaction))


async def test_an_item_gets_a_new_file_or_keeps_its_old_one() -> None:
    session = _session()
    node = _gallery(session, GalleryItem("https://x/0.png"), GalleryItem("https://x/1.png", description="old"))

    await _gallery_modal(
        session, node, _upload(url="https://x/new.png"), index=1, description="new", spoiler="yes"
    ).on_submit(make_interaction())
    assert node.gallery_items[1] == GalleryItem("https://x/new.png", "new", True)

    await _gallery_modal(session, node, index=0, description="only the text").on_submit(make_interaction())
    assert node.gallery_items[0] == GalleryItem("https://x/0.png", "only the text", False)  # the file stays


async def test_an_item_that_is_edited_cannot_get_a_file_that_is_no_media() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/0.png"))

    await _gallery_modal(session, node, _upload(filename="a.txt", content_type=None), index=0).on_submit(interaction)

    assert node.gallery_items[0].media_url == "https://x/0.png"
    assert _problem("not_media") in view_text(shown_view(interaction))


# ------------------------------------------------------------------ the media of the whole message


def _use_up_the_media(session: ContainerBuilderSession, *, left: int = 0) -> None:
    """Galleries of ten pictures until only `left` of the pictures a message may hold are free."""
    remaining = MAX_V2_TOTAL_MEDIA_ITEMS - left
    while remaining > 0:
        count = min(MAX_V2_MEDIA_GALLERY_ITEMS, remaining)
        _gallery(session, *[GalleryItem(f"https://x/{remaining}-{n}.png") for n in range(count)])
        remaining -= count


async def test_pictures_beyond_the_media_limit_of_the_message_are_refused() -> None:
    session, interaction = _session(), make_interaction()
    _use_up_the_media(session)
    empty = _gallery(session)

    await _gallery_modal(session, empty, _upload()).on_submit(interaction)

    assert empty.gallery_items == []
    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))


async def test_the_pictures_of_one_upload_may_not_cross_the_media_limit_either() -> None:
    session, interaction = _session(), make_interaction()
    _use_up_the_media(session, left=2)
    empty = _gallery(session)

    await _gallery_modal(session, empty, _upload(), _upload(), _upload()).on_submit(interaction)

    assert empty.gallery_items == []
    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))


async def test_the_last_pictures_the_message_has_room_for_are_taken() -> None:
    session, interaction = _session(), make_interaction()
    _use_up_the_media(session, left=2)
    empty = _gallery(session)

    await _gallery_modal(session, empty, _upload(url="https://x/a.png"), _upload(url="https://x/b.png")).on_submit(
        interaction
    )

    assert [item.media_url for item in empty.gallery_items] == ["https://x/a.png", "https://x/b.png"]


def test_the_gallery_modal_offers_only_as_many_files_as_the_message_has_room_for() -> None:
    session = _session()
    _use_up_the_media(session, left=3)
    empty = _gallery(session)

    assert MediaGalleryItemModal(session, node_id=empty.id, item_index=None).media_input.max_values == 3


async def test_a_new_thumbnail_is_refused_when_the_message_holds_the_most_media() -> None:
    session, interaction = _session(), make_interaction()
    _use_up_the_media(session)
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, _upload()).on_submit(interaction)

    assert not node.has_thumbnail
    assert t(LANGUAGE, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS) in view_text(shown_view(interaction))


async def test_a_thumbnail_can_be_replaced_when_the_message_holds_the_most_media() -> None:
    session, interaction = _session(), make_interaction()
    _use_up_the_media(session, left=1)
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text", thumbnail_url="https://x/old.png")

    await _thumbnail_modal(session, node, _upload(url="https://x/new.png")).on_submit(interaction)

    assert node.thumbnail_url == "https://x/new.png"


# ------------------------------------------------------------------ pictures by link, and the check of every picture

LINK = "https://i.imgur.com/yed5Zfk.png"


async def test_a_link_becomes_the_thumbnail_of_the_text(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, link=f"  {LINK} ", description="A cat").on_submit(interaction)

    assert (node.thumbnail_url, node.thumbnail_description) == (LINK, "A cat")
    media_network.assert_awaited_once_with(LINK)
    interaction.response.defer.assert_awaited_once_with()  # (the file is looked at first: the answer may take a moment)
    assert isinstance(shown_view(interaction), ComponentKindListView)


async def test_nothing_is_looked_at_when_the_thumbnail_is_removed(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text", thumbnail_url="https://x/old.png")

    await _thumbnail_modal(session, node).on_submit(interaction)

    media_network.assert_not_awaited()
    interaction.response.defer.assert_not_awaited()
    assert node.thumbnail_url is None


async def test_a_thumbnail_is_an_upload_or_a_link_not_both(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, _upload(), link=LINK).on_submit(interaction)

    assert node.thumbnail_url is None
    assert _problem("both") in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


@pytest.mark.parametrize(("link", "key"), [("not a link", "invalid_url"), ("https://10.0.0.1/a.png", "url_not_allowed")])
async def test_a_link_that_may_not_be_requested_is_no_thumbnail(media_network: AsyncMock, link: str, key: str) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, link=link).on_submit(interaction)

    assert node.thumbnail_url is None and _problem(key) in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_a_video_is_no_thumbnail() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, link="https://example.com/clip.mp4").on_submit(interaction)

    assert node.thumbnail_url is None and _problem("video_not_allowed") in view_text(shown_view(interaction))


@pytest.mark.parametrize("key", ["timeout", "not_found", "forbidden", "unreachable", "ssl_error", "broken"])
async def test_what_goes_wrong_while_the_link_of_a_thumbnail_is_requested_is_told(
    media_network: AsyncMock, key: str
) -> None:
    media_network.side_effect = MediaCheckError(key, status=403)
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")

    await _thumbnail_modal(session, node, link=LINK).on_submit(interaction)

    assert node.thumbnail_url is None
    assert _problem(key, status=403) in view_text(shown_view(interaction))


async def test_the_limits_of_the_message_are_checked_before_the_link_is_requested(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")
    _fill(session, MAX_USER_COMPONENTS - 2)

    await _thumbnail_modal(session, node, link=LINK).on_submit(interaction)

    assert t(LANGUAGE, "errors.component_limit", limit=MAX_USER_COMPONENTS) in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_a_thumbnail_that_discord_refuses_is_taken_back() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(
        session,
        ComponentKind.TEXT_DISPLAY,
        content="Text",
        thumbnail_url="https://x/old.png",
        thumbnail_description="old",
        thumbnail_spoiler=True,
    )
    interaction.response.edit_message.side_effect = [discord_refusal(), None]

    await _thumbnail_modal(session, node, link=LINK, description="new").on_submit(interaction)

    assert (node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler) == ("https://x/old.png", "old", True)
    assert _problem("rejected", problems="> Link: Not a well formed URL.") in view_text(shown_view(interaction))


async def test_an_error_of_discord_that_is_no_refusal_is_left_to_the_error_handler_for_a_thumbnail() -> None:
    session, interaction = _session(), make_interaction()
    node = _add(session, ComponentKind.TEXT_DISPLAY, content="Text")
    interaction.response.edit_message.side_effect = discord_refusal(status=500, code=0, text="Internal Server Error")

    with pytest.raises(HTTPException):
        await _thumbnail_modal(session, node, link=LINK).on_submit(interaction)


async def test_links_become_new_items_images_and_videos_alike(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/old.png"))
    links = f"{LINK}\n\n  https://example.com/clip.mp4  \nhttps://example.com/b.webm\n"

    await _gallery_modal(session, node, links=links, description="Three").on_submit(interaction)

    assert [i.media_url for i in node.gallery_items] == [
        "https://x/old.png",
        LINK,
        "https://example.com/clip.mp4",
        "https://example.com/b.webm",
    ]
    assert media_network.await_count == 3
    interaction.response.defer.assert_awaited_once_with()
    assert isinstance(shown_view(interaction), MediaGalleryItemsView)


async def test_a_gallery_takes_files_or_links_not_both(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session)

    await _gallery_modal(session, node, _upload(), links=LINK).on_submit(interaction)

    assert node.gallery_items == [] and _problem("both") in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_not_more_links_than_a_gallery_can_ever_hold_are_looked_at(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session)
    links = "\n".join(f"https://example.com/{n}.png" for n in range(MAX_V2_MEDIA_GALLERY_ITEMS + 1))

    await _gallery_modal(session, node, links=links).on_submit(interaction)

    assert node.gallery_items == []
    assert _problem("too_many", max=MAX_V2_MEDIA_GALLERY_ITEMS) in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_more_links_than_the_gallery_has_room_for_are_refused_before_any_is_requested(
    media_network: AsyncMock,
) -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, *[GalleryItem(f"https://x/{n}.png") for n in range(MAX_V2_MEDIA_GALLERY_ITEMS - 1)])

    await _gallery_modal(session, node, links=f"{LINK}\nhttps://example.com/b.png").on_submit(interaction)

    assert len(node.gallery_items) == MAX_V2_MEDIA_GALLERY_ITEMS - 1
    assert t(LANGUAGE, "errors.gallery_max_items", max=MAX_V2_MEDIA_GALLERY_ITEMS) in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_a_link_that_is_no_picture_spoils_the_whole_gallery_upload_and_is_numbered(
    media_network: AsyncMock,
) -> None:
    media_network.side_effect = lambda url: MediaHead(DOCUMENT if "page" in url else PNG, 20)
    session, interaction = _session(), make_interaction()
    node = _gallery(session)

    await _gallery_modal(session, node, links=f"{LINK}\nhttps://example.com/page").on_submit(interaction)

    assert node.gallery_items == []
    assert _problem("not_media", "#2") in view_text(shown_view(interaction))


async def test_the_link_of_an_item_that_is_edited_replaces_its_media() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/0.png"), GalleryItem("https://x/1.png"))

    await _gallery_modal(session, node, links=LINK, index=1).on_submit(interaction)

    assert [i.media_url for i in node.gallery_items] == ["https://x/0.png", LINK]


async def test_an_item_that_is_edited_takes_one_link_only(media_network: AsyncMock) -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/0.png"))

    await _gallery_modal(session, node, links=f"{LINK}\n{LINK}", index=0).on_submit(interaction)

    assert node.gallery_items[0].media_url == "https://x/0.png"
    assert _problem("too_many", max=1) in view_text(shown_view(interaction))
    media_network.assert_not_awaited()


async def test_a_link_that_does_not_work_leaves_the_item_as_it_is(media_network: AsyncMock) -> None:
    media_network.side_effect = MediaCheckError("not_found", status=404)
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/0.png"))

    await _gallery_modal(session, node, links=LINK, index=0).on_submit(interaction)

    assert node.gallery_items[0].media_url == "https://x/0.png"
    assert _problem("not_found", status=404) in view_text(shown_view(interaction))


async def test_gallery_items_that_discord_refuses_are_taken_back() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session, GalleryItem("https://x/old.png"))
    interaction.response.edit_message.side_effect = [discord_refusal(), None]

    await _gallery_modal(session, node, links=LINK).on_submit(interaction)

    assert [i.media_url for i in node.gallery_items] == ["https://x/old.png"]
    assert _problem("rejected", problems="> Link: Not a well formed URL.") in view_text(shown_view(interaction))


async def test_an_error_of_discord_that_is_no_refusal_is_left_to_the_error_handler_for_a_gallery() -> None:
    session, interaction = _session(), make_interaction()
    node = _gallery(session)
    interaction.response.edit_message.side_effect = discord_refusal(status=500, code=0, text="Internal Server Error")

    with pytest.raises(HTTPException):
        await _gallery_modal(session, node, links=LINK).on_submit(interaction)

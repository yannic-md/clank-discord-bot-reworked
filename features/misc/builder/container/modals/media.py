from discord import HTTPException, Interaction
from discord.ui import FileUpload, Label, Modal, RadioGroup, TextInput

from core.discord_api.limits import (
    MAX_V2_MEDIA_GALLERY_ITEM_DESCRIPTION,
    MAX_V2_MEDIA_GALLERY_ITEMS,
    MAX_V2_THUMBNAIL_DESCRIPTION,
    MAX_V2_TOTAL_MEDIA_ITEMS,
)
from features.misc.builder.container.modals.fields import spoiler_group, spoiler_label
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, GalleryItem
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.util.tree import find_node, find_parent, media_count, remaining_budget
from features.misc.builder.media_check import (
    MediaCheckError,
    MediaPick,
    link_field,
    rejected_text,
    screen_media,
    upload_hint,
    verify_media,
)
from features.misc.builder.session import with_stand_ins


class ThumbnailModal(Modal):
    """Modal to set, replace or remove the thumbnail shown next to a text display - the image is an upload or a link."""

    def __init__(self, session: ContainerBuilderSession, *, node_id: int) -> None:
        """`node_id` is the text display the thumbnail belongs to."""
        super().__init__(title=t(session.language, "modals.thumbnail.title"))
        self.session = session
        self.node_id = node_id

        node = find_node(session, node_id)
        assert node is not None

        # Neither the upload nor the link can be required by Discord (one of them is enough, and an existing thumbnail
        # is removed by saving without any): a missing image is told by `on_submit`.
        self.media_input: FileUpload = FileUpload(required=False, min_values=0, max_values=1)
        self.link_input: TextInput = link_field(session.language, ts(session.language, "modals.images.thumbnail_link"))
        self.description_input: TextInput = TextInput(
            label=t(session.language, "modals.description.field"),
            placeholder=t(session.language, "modals.description.placeholder"),
            required=False,
            max_length=MAX_V2_THUMBNAIL_DESCRIPTION,
        )
        self.spoiler_input: RadioGroup = spoiler_group(session.language)

        media_label = ts(session.language, "modals.images.thumbnail")
        self.add_item(Label(text=media_label, description=upload_hint(session.language), component=self.media_input))
        self.add_item(self.link_input)
        self.add_item(self.description_input)
        self.add_item(spoiler_label(session.language, self.spoiler_input))

    async def on_submit(self, interaction: Interaction) -> None:
        """Apply the uploaded or linked image as thumbnail - or remove the existing one if there is none - and show the
        list."""
        from features.misc.builder.container.views.base import show
        from features.misc.builder.container.views.component_list import ComponentKindListView

        session = self.session
        node = find_node(session, self.node_id)
        assert node is not None

        parent = find_parent(session, self.node_id)
        parent_id = parent.id if parent else None
        session.active_selection[(parent_id, ComponentKind.TEXT_DISPLAY)] = node.id

        async def back(error: str | None = None) -> None:
            """Show the text display list, optionally with the error `error`."""
            view = ComponentKindListView(session, kind=ComponentKind.TEXT_DISPLAY, parent_id=parent_id, error=error)
            await show(interaction, view)

        description = self.description_input.value.strip() or None
        spoiler = self.spoiler_input.value == "yes"

        try:
            links: str = with_stand_ins(session.hand_over, self.link_input.value)
            pick: MediaPick = screen_media(self.media_input.values, links)
        except MediaCheckError as failure:
            await back(failure.text(session.language))
            return

        if pick.empty:
            if not node.has_thumbnail:
                await back(t(session.language, "errors.thumbnail_no_image"))
                return

            if description is not None or spoiler:
                await back(t(session.language, "errors.thumbnail_needs_image"))
                return

            # An empty submission removes the existing thumbnail.
            node.thumbnail_url = None
            node.thumbnail_description = None
            node.thumbnail_spoiler = False
            await back()
            return

        if not node.has_accessory and remaining_budget(session) < 2:
            await back(t(session.language, "errors.component_limit", limit=MAX_USER_COMPONENTS))
            return

        if not node.has_thumbnail and media_count(session.components) >= MAX_V2_TOTAL_MEDIA_ITEMS:
            await back(t(session.language, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS))
            return

        try:
            urls: list[str] = await verify_media(interaction, pick)
        except MediaCheckError as failure:
            await back(failure.text(session.language))
            return

        previous = (node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler)
        node.thumbnail_url = urls[0]
        node.thumbnail_description = description
        node.thumbnail_spoiler = spoiler

        try:
            await back()
        except HTTPException as refusal:
            explanation = rejected_text(session.language, refusal)
            if explanation is None:
                raise

            node.thumbnail_url, node.thumbnail_description, node.thumbnail_spoiler = previous
            await back(explanation)


class MediaGalleryItemModal(Modal):
    """Modal to add gallery items (by upload or by link), or to replace the media of one existing item."""

    def __init__(self, session: ContainerBuilderSession, *, node_id: int, item_index: int | None) -> None:
        """`node_id` is the media gallery, `item_index` the item to edit (`None` to add new ones)."""
        super().__init__(title=t(session.language, "modals.gallery.title"))
        self.session = session
        self.node_id = node_id
        self.item_index = item_index

        node = find_node(session, node_id)
        assert node is not None
        existing = node.gallery_items[item_index] if item_index is not None else None

        # Adding accepts as many files (or links) at once as the gallery still has free slots (each one becomes its own
        # item); editing always targets exactly one item.
        room_in_gallery = MAX_V2_MEDIA_GALLERY_ITEMS - len(node.gallery_items)
        room_in_message = MAX_V2_TOTAL_MEDIA_ITEMS - media_count(session.components)
        free_slots = max(1, min(room_in_gallery, room_in_message))
        max_files = free_slots if existing is None else 1
        # Neither the upload nor the links can be required by Discord (one of them is enough); `min_values=0` also keeps
        # the current media when editing - a missing file when adding is told by `on_submit`.
        self.media_input: FileUpload = FileUpload(required=False, min_values=0, max_values=max_files)
        self.link_input: TextInput = link_field(
            session.language,
            t(session.language, "modals.gallery.link_edit")
            if existing
            else t(session.language, "modals.gallery.links_add", max=max_files),
            several=existing is None,
        )
        self.description_input: TextInput = TextInput(
            label=t(session.language, "modals.description.field" if existing else "modals.gallery.description_all"),
            placeholder=t(session.language, "modals.description.placeholder"),
            required=False,
            max_length=MAX_V2_MEDIA_GALLERY_ITEM_DESCRIPTION,
            default=existing.description if existing else None,
        )
        self.spoiler_input: RadioGroup = spoiler_group(session.language, spoiler=bool(existing and existing.spoiler))
        media_label = (
            t(session.language, "modals.gallery.media_edit")
            if existing
            else t(session.language, "modals.gallery.media_add", max=max_files)
        )
        self.add_item(Label(text=media_label, description=upload_hint(session.language), component=self.media_input))
        self.add_item(self.link_input)
        self.add_item(self.description_input)
        self.add_item(spoiler_label(session.language, self.spoiler_input))

    async def on_submit(self, interaction: Interaction) -> None:
        """Check the uploads and links, add or update the gallery items and show the gallery screen."""
        from features.misc.builder.container.views.base import show
        from features.misc.builder.container.views.gallery import MediaGalleryItemsView

        session = self.session
        node = find_node(session, self.node_id)
        assert node is not None

        description = self.description_input.value.strip() or None
        spoiler = self.spoiler_input.value == "yes"

        async def back(active_index: int | None, problem: str | None = None) -> None:
            """Show the gallery screen with `active_index` selected, optionally with the error `problem`."""
            view = MediaGalleryItemsView(session, node_id=self.node_id, active_index=active_index, error=problem)
            await show(interaction, view)

        # Check everything up front so a single bad file doesn't leave a half-filled gallery. (How many fit into the gallery
        # and the message is told below, in words of its own - here only an absurd number of links is turned away.)
        try:
            pick: MediaPick = screen_media(
                self.media_input.values,
                with_stand_ins(session.hand_over, self.link_input.value),
                allow_video=True,
                limit=MAX_V2_MEDIA_GALLERY_ITEMS if self.item_index is None else 1,
            )
        except MediaCheckError as failure:
            await back(self.item_index, failure.text(session.language))
            return

        if self.item_index is None:
            if pick.empty:
                await back(None, t(session.language, "errors.gallery_no_file"))
                return

            if len(node.gallery_items) + pick.count > MAX_V2_MEDIA_GALLERY_ITEMS:
                error_text = t(session.language, "errors.gallery_max_items", max=MAX_V2_MEDIA_GALLERY_ITEMS)
                await back(None, error_text)
                return

            if media_count(session.components) + pick.count > MAX_V2_TOTAL_MEDIA_ITEMS:
                await back(None, t(session.language, "errors.media_total", max=MAX_V2_TOTAL_MEDIA_ITEMS))
                return

        try:
            urls: list[str] = await verify_media(interaction, pick)
        except MediaCheckError as failure:
            await back(self.item_index, failure.text(session.language))
            return

        previous = list(node.gallery_items)
        if self.item_index is not None:
            existing = node.gallery_items[self.item_index]
            media_url = urls[0] if urls else existing.media_url
            node.gallery_items[self.item_index] = GalleryItem(media_url=media_url, description=description, spoiler=spoiler)
            selected: int = self.item_index
        else:
            selected = len(node.gallery_items)
            node.gallery_items.extend(GalleryItem(media_url=url, description=description, spoiler=spoiler) for url in urls)

        try:
            await back(selected)
        except HTTPException as refusal:
            explanation = rejected_text(session.language, refusal)
            if explanation is None:
                raise

            node.gallery_items[:] = previous
            await back(self.item_index, explanation)

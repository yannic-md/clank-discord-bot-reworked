from datetime import datetime

from discord import Embed, Interaction, TextStyle
from discord.ui import FileUpload, Label, Modal, TextInput

from core.discord_api.limits import MAX_EMBED_AUTHOR_NAME, MAX_EMBED_FOOTER_TEXT, MAX_EMBED_URL
from core.i18n.translator import translate
from features.misc.builder.embed.modals.errors import apply_with_icon, reject, show_applied
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.validation import convert_to_datetime, format_timestamp_for_input
from features.misc.builder.media_check import (
    MediaCheckError,
    MediaPick,
    link_field,
    screen_media,
    upload_hint,
    verify_media,
)
from features.misc.builder.session import with_stand_ins
from features.misc.builder.validation import is_valid_url


class EmbedImagesModal(Modal):
    """Modal to set or clear the thumbnail and main image of the active embed - each by upload or by link."""

    def __init__(self, session: BuilderSession) -> None:
        """Offer an upload slot and a link field each for the thumbnail and the image."""
        super().__init__(title=translate(session.language, "builder.embed.modals.images.title"))
        self.session: BuilderSession = session
        language = session.language

        self.thumbnail_input: FileUpload = FileUpload(required=False, max_values=1)
        self.thumbnail_link_input: TextInput = link_field(
            language, translate(language, "builder.modals.images.thumbnail_link")
        )
        self.image_input: FileUpload = FileUpload(required=False, max_values=1)
        self.image_link_input: TextInput = link_field(
            language, translate(language, "builder.embed.modals.images.image_link")
        )

        self.add_item(
            Label(
                text=translate(language, "builder.modals.images.thumbnail"),
                description=upload_hint(language),
                component=self.thumbnail_input,
            )
        )
        self.add_item(self.thumbnail_link_input)
        self.add_item(
            Label(
                text=translate(language, "builder.embed.modals.images.image"),
                description=upload_hint(language),
                component=self.image_input,
            )
        )
        self.add_item(self.image_link_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Check the uploads and links, set them as thumbnail and image (an empty slot clears it) and return to the main
        screen."""
        language = self.session.language
        try:
            thumbnail: MediaPick = screen_media(
                self.thumbnail_input.values,
                with_stand_ins(self.session.hand_over, self.thumbnail_link_input.value),
                slot=translate(language, "builder.media_check.slots.thumbnail"),
            )
            image: MediaPick = screen_media(
                self.image_input.values,
                with_stand_ins(self.session.hand_over, self.image_link_input.value),
                slot=translate(language, "builder.media_check.slots.banner"),
            )
            thumbnail_urls: list[str] = await verify_media(interaction, thumbnail)
            image_urls: list[str] = await verify_media(interaction, image)
        except MediaCheckError as error:
            await reject(interaction, self.session, error.text(language))
            return

        embed: Embed = self.session.active_embed
        backup: Embed = embed.copy()
        embed.set_thumbnail(url=thumbnail_urls[0] if thumbnail_urls else None)
        embed.set_image(url=image_urls[0] if image_urls else None)
        await show_applied(interaction, self.session, backup)


class EmbedAuthorModal(Modal):
    """Modal to edit the author name, URL and icon of the active embed."""

    def __init__(self, session: BuilderSession) -> None:
        """Pre-fill the fields with the active embed's author."""
        super().__init__(title=translate(session.language, "builder.embed.modals.author.title"))
        self.session: BuilderSession = session
        embed: Embed = session.active_embed

        self.name_input: TextInput = TextInput(
            label=translate(session.language, "builder.embed.modals.author.name.question"),
            placeholder=translate(session.language, "builder.embed.modals.author.name.placeholder"),
            required=False,
            max_length=MAX_EMBED_AUTHOR_NAME,
            default=embed.author.name,
        )

        self.url_input: TextInput = TextInput(
            label=translate(session.language, "builder.embed.modals.author.url.question"),
            placeholder=translate(session.language, "builder.embed.modals.author.url.placeholder"),
            required=False,
            max_length=MAX_EMBED_URL,
            default=embed.author.url,
        )
        self.icon_input: FileUpload = FileUpload(required=False, max_values=1)
        self.icon_link_input: TextInput = link_field(
            session.language, translate(session.language, "builder.embed.modals.author.icon_link")
        )

        self.add_item(self.name_input)
        self.add_item(self.url_input)
        self.add_item(
            Label(
                text=translate(session.language, "builder.embed.modals.author.icon"),
                description=upload_hint(session.language),
                component=self.icon_input,
            )
        )
        self.add_item(self.icon_link_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Validate the input, apply the author to the active embed and return to the main screen."""
        from features.misc.builder.embed.views import EmbedBuilderGUI, show

        language = self.session.language
        embed: Embed = self.session.active_embed
        name: str = self.name_input.value.strip()
        url: str = with_stand_ins(self.session.hand_over, self.url_input.value.strip())
        icon_link: str = self.icon_link_input.value
        icon_given: bool = bool(self.icon_input.values or icon_link.strip())

        if not name:
            if url or icon_given:
                await reject(
                    interaction, self.session, translate(language, "builder.embed.errors.author_fields_without_name")
                )
                return

            embed.remove_author()
            await show(interaction, EmbedBuilderGUI(self.session))
            return

        if url and not is_valid_url(url):
            await reject(interaction, self.session, translate(language, "builder.embed.errors.invalid_url"))
            return

        await apply_with_icon(
            interaction,
            self.session,
            removed=len(embed.author.name or ""),
            added=len(name),
            uploads=self.icon_input.values,
            link=icon_link,
            apply=lambda target, icon_url: target.set_author(name=name, url=url or None, icon_url=icon_url),
        )


class EmbedFooterModal(Modal):
    """Modal to edit the footer text and icon of the active embed."""

    def __init__(self, session: BuilderSession) -> None:
        """Pre-fill the fields with the active embed's footer."""
        super().__init__(title=translate(session.language, "builder.embed.modals.footer.title"))
        self.session: BuilderSession = session
        embed: Embed = session.active_embed

        self.text_input: TextInput = TextInput(
            label=translate(session.language, "builder.embed.modals.footer.text.question"),
            placeholder=translate(session.language, "builder.embed.modals.footer.text.placeholder"),
            style=TextStyle.paragraph,
            required=False,
            max_length=MAX_EMBED_FOOTER_TEXT,
            default=embed.footer.text,
        )
        self.icon_input: FileUpload = FileUpload(required=False, max_values=1)
        self.icon_link_input: TextInput = link_field(
            session.language, translate(session.language, "builder.embed.modals.footer.icon_link")
        )

        self.add_item(self.text_input)
        self.add_item(
            Label(
                text=translate(session.language, "builder.embed.modals.footer.icon"),
                description=upload_hint(session.language),
                component=self.icon_input,
            )
        )
        self.add_item(self.icon_link_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Validate the input, apply the footer to the active embed and return to the main screen."""
        from features.misc.builder.embed.views import EmbedBuilderGUI, show

        language = self.session.language
        embed: Embed = self.session.active_embed
        text: str = self.text_input.value.strip()
        icon_link: str = self.icon_link_input.value
        icon_given: bool = bool(self.icon_input.values or icon_link.strip())

        if not text:
            if icon_given:
                await reject(interaction, self.session, translate(language, "builder.embed.errors.footer_icon_without_text"))
                return

            embed.remove_footer()
            await show(interaction, EmbedBuilderGUI(self.session))
            return

        await apply_with_icon(
            interaction,
            self.session,
            removed=len(embed.footer.text or ""),
            added=len(text),
            uploads=self.icon_input.values,
            link=icon_link,
            apply=lambda target, icon_url: target.set_footer(text=text, icon_url=icon_url),
        )


class EmbedTimestampModal(Modal):
    """Modal to edit the timestamp of the active embed."""

    def __init__(self, session: BuilderSession) -> None:
        """Pre-fill the field with the active embed's timestamp."""
        super().__init__(title=translate(session.language, "builder.embed.modals.timestamp.title"))
        self.session: BuilderSession = session
        embed: Embed = session.active_embed
        timestamp: datetime | None = embed.timestamp

        self.timestamp_input: TextInput = TextInput(
            label=translate(session.language, "builder.embed.modals.timestamp.timestamp"),
            required=False,
            max_length=100,
            placeholder=translate(session.language, "builder.embed.modals.timestamp.placeholder"),
            default=format_timestamp_for_input(timestamp) if timestamp is not None else None,
        )
        self.add_item(self.timestamp_input)

    async def on_submit(self, interaction: Interaction) -> None:
        """Parse the timestamp (empty removes it), apply it to the active embed and return to the main screen."""
        from features.misc.builder.embed.views import EmbedBuilderGUI, show

        embed: Embed = self.session.active_embed
        text: str = self.timestamp_input.value.strip()

        if not text:
            embed.timestamp = None

        else:
            try:
                embed.timestamp = convert_to_datetime(text)
            except ValueError:
                await reject(
                    interaction, self.session, translate(self.session.language, "builder.embed.errors.invalid_timestamp")
                )
                return

        await show(interaction, EmbedBuilderGUI(self.session))

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Attachment, Colour, Embed

from core.i18n.translator import translate
from features.misc.builder.embed.modals import (
    EmbedAuthorModal,
    EmbedColourModal,
    EmbedFooterModal,
    EmbedImagesModal,
    EmbedTimestampModal,
    EmbedTitleDescModal,
    MessageContentModal,
)
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.validation import text_limit_problem
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from tests.interactive.screen_support import LANGUAGE, make_interaction, shown_view
from tests.shared_support import reread


def _tr(key: str) -> str:
    return translate(LANGUAGE, key)


def _answer(value: str) -> SimpleNamespace:
    return SimpleNamespace(value=value)


def _uploads(*files: MagicMock) -> SimpleNamespace:
    return SimpleNamespace(values=list(files))


def _image(url: str = "https://cdn.example/a.png") -> MagicMock:
    attachment = MagicMock(spec=Attachment)
    attachment.filename, attachment.content_type, attachment.url = "image.png", "image/png", url
    return attachment


def _document() -> MagicMock:
    attachment = MagicMock(spec=Attachment)
    attachment.filename, attachment.content_type, attachment.url = "notes.txt", "text/plain", "https://cdn.example/notes.txt"
    return attachment


def _error(interaction: MagicMock) -> str | None:
    return interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][-1].description


def _full_message(session: BuilderSession) -> None:
    """Other embeds that hold nearly all the text a message may have, in front of the active one."""
    session.embeds[:] = [Embed(description="x" * 5998), Embed()]
    session.active_embed_index = 1


def _over(added: int) -> str:
    return text_limit_problem(LANGUAGE, 5998 + added - 6000)


def _apart() -> MagicMock:
    """An interaction for a message that is full: the error cannot be added to the screen, so it is sent on its own."""
    interaction = make_interaction()
    interaction.response.send_message = AsyncMock()
    return interaction


def _sent_apart(interaction: MagicMock) -> str:
    interaction.response.send_message.assert_awaited_once()
    assert interaction.response.send_message.await_args_list[-1].kwargs == {"ephemeral": True}
    return interaction.response.send_message.await_args_list[-1].args[0]


# ------------------------------------------------------------------ the text of the message


def test_the_text_modal_starts_with_the_text_of_the_message(session: BuilderSession) -> None:
    assert MessageContentModal(session).content_input.default is None

    session.content = "Hello"
    assert MessageContentModal(session).content_input.default == "Hello"


async def test_the_text_is_stored_and_the_roles_in_it_become_mentions(session: BuilderSession) -> None:
    interaction = make_interaction()
    interaction.guild = SimpleNamespace(roles=[SimpleNamespace(name="Mod", mention="<@&5>")])
    modal = MessageContentModal(session)
    modal.content_input = _answer("  Hello @Mod  ")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert session.content == "Hello <@&5>" and isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_the_text_is_stored_as_typed_where_there_is_no_guild(session: BuilderSession) -> None:
    interaction = make_interaction()
    interaction.guild = None
    modal = MessageContentModal(session)
    modal.content_input = _answer("Hello @Mod")  # type: ignore[assignment]

    await modal.on_submit(interaction)

    assert session.content == "Hello @Mod"


# ------------------------------------------------------------------ title, description and link


def _title_modal(session: BuilderSession, *, name: str = "", description: str = "", url: str = "") -> EmbedTitleDescModal:
    modal = EmbedTitleDescModal(session)
    modal.name_input, modal.description_input, modal.url_input = _answer(name), _answer(description), _answer(url)  # type: ignore[assignment]
    return modal


def test_the_title_modal_starts_with_the_texts_of_the_embed(session: BuilderSession) -> None:
    session.embeds[:] = [Embed(title="T", description="D", url="https://example.com")]

    modal = EmbedTitleDescModal(session)

    assert (modal.name_input.default, modal.description_input.default, modal.url_input.default) == (
        "T",
        "D",
        "https://example.com",
    )


async def test_title_description_and_link_are_set_and_what_is_left_empty_is_removed(session: BuilderSession) -> None:
    session.embeds[:] = [Embed(title="Old", description="Old", url="https://old.example")]
    interaction = make_interaction()

    await _title_modal(session, name=" New ", description="Text", url="https://example.com").on_submit(interaction)

    embed = session.active_embed
    assert (embed.title, embed.description, embed.url) == ("New", "Text", "https://example.com")
    assert isinstance(shown_view(interaction), EmbedBuilderGUI)

    await _title_modal(session).on_submit(make_interaction())
    assert (embed.title, embed.description, embed.url) == (None, None, None)


async def test_a_link_that_is_no_link_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _title_modal(session, name="T", url="not a link").on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.invalid_url") and session.active_embed.title is None


async def test_a_link_needs_a_title_or_a_description_to_sit_on(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _title_modal(session, url="https://example.com").on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.url_needs_title_or_description")
    assert session.active_embed.url is None


async def test_text_that_exceeds_what_a_message_holds_is_refused(session: BuilderSession) -> None:
    _full_message(session)
    interaction = _apart()

    await _title_modal(session, name="y" * 200).on_submit(interaction)

    assert _sent_apart(interaction) == _over(200) and session.active_embed.title is None


async def test_the_text_that_is_replaced_does_not_count_against_the_limit(session: BuilderSession) -> None:
    _full_message(session)
    session.active_embed.description = "z" * 2  # it fills the message to the last character ...
    interaction = make_interaction()

    await _title_modal(session, description="y" * 2).on_submit(interaction)  # ... and is swapped for as much text

    assert session.active_embed.description == "yy"


# ------------------------------------------------------------------ the colour


def _colour_modal(session: BuilderSession, value: str) -> EmbedColourModal:
    modal = EmbedColourModal(session)
    modal.colour_input = _answer(value)  # type: ignore[assignment]
    return modal


def test_the_colour_modal_starts_with_the_colour_of_the_embed(session: BuilderSession) -> None:
    assert EmbedColourModal(session).colour_input.default is None

    session.active_embed.colour = Colour.from_rgb(1, 2, 3)
    assert EmbedColourModal(session).colour_input.default == "#010203"


async def test_an_empty_colour_removes_it(session: BuilderSession) -> None:
    session.active_embed.colour = Colour.red()
    interaction = make_interaction()

    await _colour_modal(session, "  ").on_submit(interaction)

    assert reread(session.active_embed.colour) is None and isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_a_colour_that_is_none_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _colour_modal(session, "reddish").on_submit(interaction)

    assert _error(interaction) == _tr("builder.errors.invalid_color") and session.active_embed.colour is None


async def test_a_colour_is_set_and_an_embed_with_nothing_else_gets_a_title_to_show_it(session: BuilderSession) -> None:
    await _colour_modal(session, "#ff0000").on_submit(make_interaction())

    embed = session.active_embed
    assert embed.colour == Colour.from_rgb(255, 0, 0)
    assert embed.title == _tr("builder.embed.placeholders.embed_placeholder_title")


async def test_an_embed_that_has_a_text_keeps_it_when_it_gets_a_colour(session: BuilderSession) -> None:
    session.active_embed.description = "Text"

    await _colour_modal(session, "5865F2").on_submit(make_interaction())

    assert session.active_embed.colour == Colour.from_rgb(0x58, 0x65, 0xF2) and session.active_embed.title is None


async def test_a_colour_whose_title_would_not_fit_is_refused(session: BuilderSession) -> None:
    _full_message(session)
    interaction = _apart()

    await _colour_modal(session, "#ff0000").on_submit(interaction)

    placeholder = _tr("builder.embed.placeholders.embed_placeholder_title")
    assert _sent_apart(interaction) == _over(len(placeholder)) and session.active_embed.colour is None


async def test_a_colour_for_an_embed_with_a_text_needs_no_room_for_a_title(session: BuilderSession) -> None:
    _full_message(session)
    session.active_embed.description = "y"

    await _colour_modal(session, "#ff0000").on_submit(make_interaction())

    assert session.active_embed.colour == Colour.from_rgb(255, 0, 0)


# ------------------------------------------------------------------ images


def _images_modal(
    session: BuilderSession, *, thumbnail: tuple[MagicMock, ...] = (), image: tuple[MagicMock, ...] = ()
) -> EmbedImagesModal:
    modal = EmbedImagesModal(session)
    modal.thumbnail_input, modal.image_input = _uploads(*thumbnail), _uploads(*image)  # type: ignore[assignment]
    return modal


async def test_the_uploads_become_the_thumbnail_and_the_image(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _images_modal(
        session, thumbnail=(_image("https://cdn.example/t.png"),), image=(_image("https://cdn.example/i.png"),)
    ).on_submit(interaction)

    assert session.active_embed.thumbnail.url == "https://cdn.example/t.png"
    assert session.active_embed.image.url == "https://cdn.example/i.png"
    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_an_empty_slot_clears_its_image(session: BuilderSession) -> None:
    session.active_embed.set_thumbnail(url="https://cdn.example/t.png").set_image(url="https://cdn.example/i.png")

    await _images_modal(session).on_submit(make_interaction())

    assert session.active_embed.thumbnail.url is None and session.active_embed.image.url is None


@pytest.mark.parametrize("slot", ["thumbnail", "image"])
async def test_an_upload_that_is_no_image_is_refused(session: BuilderSession, slot: str) -> None:
    interaction = make_interaction()

    await _images_modal(session, **{slot: (_document(),)}).on_submit(interaction)

    assert _error(interaction) == _tr("builder.errors.invalid_image")
    assert session.active_embed.thumbnail.url is None and session.active_embed.image.url is None


# ------------------------------------------------------------------ author


def _author_modal(
    session: BuilderSession, *, name: str = "", url: str = "", icon: tuple[MagicMock, ...] = ()
) -> EmbedAuthorModal:
    modal = EmbedAuthorModal(session)
    modal.name_input, modal.url_input, modal.icon_input = _answer(name), _answer(url), _uploads(*icon)  # type: ignore[assignment]
    return modal


def test_the_author_modal_starts_with_the_author_of_the_embed(session: BuilderSession) -> None:
    session.active_embed.set_author(name="Name", url="https://example.com")

    modal = EmbedAuthorModal(session)

    assert (modal.name_input.default, modal.url_input.default) == ("Name", "https://example.com")


async def test_an_author_is_set_with_its_link_and_icon(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _author_modal(session, name=" Name ", url="https://example.com", icon=(_image(),)).on_submit(interaction)

    author = session.active_embed.author
    assert (author.name, author.url, author.icon_url) == ("Name", "https://example.com", "https://cdn.example/a.png")
    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_an_author_with_a_name_only_has_no_link_and_no_icon(session: BuilderSession) -> None:
    await _author_modal(session, name="Name").on_submit(make_interaction())

    author = session.active_embed.author
    assert (author.name, author.url, author.icon_url) == ("Name", None, None)


async def test_without_a_name_the_author_is_removed(session: BuilderSession) -> None:
    session.active_embed.set_author(name="Name")
    interaction = make_interaction()

    await _author_modal(session).on_submit(interaction)

    assert session.active_embed.author.name is None and isinstance(shown_view(interaction), EmbedBuilderGUI)


@pytest.mark.parametrize("extra", [{"url": "https://example.com"}, {"icon": ("image",)}])
async def test_a_link_or_an_icon_without_a_name_is_refused(session: BuilderSession, extra: dict[str, object]) -> None:
    interaction = make_interaction()
    fields = {"url": extra["url"]} if "url" in extra else {"icon": (_image(),)}

    await _author_modal(session, **fields).on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.author_fields_without_name")


async def test_an_author_link_that_is_no_link_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _author_modal(session, name="Name", url="not a link").on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.invalid_url") and session.active_embed.author.name is None


async def test_an_author_icon_that_is_no_image_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _author_modal(session, name="Name", icon=(_document(),)).on_submit(interaction)

    assert _error(interaction) == _tr("builder.errors.invalid_image") and session.active_embed.author.name is None


async def test_an_author_name_that_exceeds_what_a_message_holds_is_refused(session: BuilderSession) -> None:
    _full_message(session)
    interaction = _apart()

    await _author_modal(session, name="n" * 50).on_submit(interaction)

    assert _sent_apart(interaction) == _over(50) and session.active_embed.author.name is None


# ------------------------------------------------------------------ footer


def _footer_modal(session: BuilderSession, *, text: str = "", icon: tuple[MagicMock, ...] = ()) -> EmbedFooterModal:
    modal = EmbedFooterModal(session)
    modal.text_input, modal.icon_input = _answer(text), _uploads(*icon)  # type: ignore[assignment]
    return modal


def test_the_footer_modal_starts_with_the_footer_of_the_embed(session: BuilderSession) -> None:
    session.active_embed.set_footer(text="Footer")

    assert EmbedFooterModal(session).text_input.default == "Footer"


async def test_a_footer_is_set_with_its_icon(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _footer_modal(session, text=" Footer ", icon=(_image(),)).on_submit(interaction)

    footer = session.active_embed.footer
    assert (footer.text, footer.icon_url) == ("Footer", "https://cdn.example/a.png")
    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_a_footer_without_an_icon_has_none(session: BuilderSession) -> None:
    await _footer_modal(session, text="Footer").on_submit(make_interaction())

    assert session.active_embed.footer.icon_url is None


async def test_without_a_text_the_footer_is_removed(session: BuilderSession) -> None:
    session.active_embed.set_footer(text="Footer")

    await _footer_modal(session).on_submit(make_interaction())

    assert session.active_embed.footer.text is None


async def test_an_icon_without_a_text_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _footer_modal(session, icon=(_image(),)).on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.footer_icon_without_text")


async def test_a_footer_icon_that_is_no_image_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _footer_modal(session, text="Footer", icon=(_document(),)).on_submit(interaction)

    assert _error(interaction) == _tr("builder.errors.invalid_image") and session.active_embed.footer.text is None


async def test_a_footer_that_exceeds_what_a_message_holds_is_refused(session: BuilderSession) -> None:
    _full_message(session)
    interaction = _apart()

    await _footer_modal(session, text="f" * 50).on_submit(interaction)

    assert _sent_apart(interaction) == _over(50) and session.active_embed.footer.text is None


# ------------------------------------------------------------------ timestamp


def _timestamp_modal(session: BuilderSession, value: str) -> EmbedTimestampModal:
    modal = EmbedTimestampModal(session)
    modal.timestamp_input = _answer(value)  # type: ignore[assignment]
    return modal


def test_the_timestamp_modal_starts_with_the_timestamp_in_german_time(session: BuilderSession) -> None:
    assert EmbedTimestampModal(session).timestamp_input.default is None

    session.active_embed.timestamp = datetime(2026, 8, 14, 18, 0, tzinfo=UTC)
    assert EmbedTimestampModal(session).timestamp_input.default == "2026-08-14 20:00"


async def test_a_timestamp_is_set(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _timestamp_modal(session, "2026-08-14 20:00").on_submit(interaction)

    assert session.active_embed.timestamp == datetime(2026, 8, 14, 18, 0, tzinfo=UTC)
    assert isinstance(shown_view(interaction), EmbedBuilderGUI)


async def test_an_empty_timestamp_removes_it(session: BuilderSession) -> None:
    session.active_embed.timestamp = datetime(2026, 8, 14, 18, 0, tzinfo=UTC)

    await _timestamp_modal(session, "").on_submit(make_interaction())

    assert session.active_embed.timestamp is None


async def test_a_timestamp_nobody_can_read_is_refused(session: BuilderSession) -> None:
    interaction = make_interaction()

    await _timestamp_modal(session, "no date at all, really").on_submit(interaction)

    assert _error(interaction) == _tr("builder.embed.errors.invalid_timestamp") and session.active_embed.timestamp is None

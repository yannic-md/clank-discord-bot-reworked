from collections.abc import Sequence
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest
from discord.ui import TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.modals import templates as container_save
from features.misc.builder.container.models import ComponentKind, ComponentNode, GalleryItem
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.embed.modals import templates as embed_save
from features.misc.builder.interactive.draft import InteractiveLibrary
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.interactive.outgoing.payload import OutgoingMessage, build_outgoing
from features.misc.builder.interactive.outgoing.template_text import (
    MAX_LISTED_VARIABLES,
    fill_nodes,
    fit_texts,
    saved_status,
    variables_notice,
)
from features.misc.builder.interactive.outgoing.variables import find_variables, render_variables
from tests.interactive.fakes import sample_author, sample_channel
from tests.interactive.screen_support import (
    AnyView,
    container_session,
    embed_session,
    make_interaction,
    only,
    shown_view,
)

EN, DE = SupportedLanguage.ENGLISH, SupportedLanguage.GERMAN
MEMBER, CHANNEL = sample_author(), sample_channel()


def _outgoing(payload: MessagePayload, answers: Sequence[tuple[str, str]] = ()) -> OutgoingMessage:
    message = build_outgoing(payload, member=MEMBER, guild=CHANNEL.guild, channel=CHANNEL, answers=answers)
    assert message is not None
    return message


def _embed_payload(embed: discord.Embed, text: str = "") -> MessagePayload:
    return MessagePayload(text, PayloadKind.EMBED, "Template", [dict(embed.to_dict())])


def _container_payload(*nodes: ComponentNode) -> MessagePayload:
    box = ComponentNode(id=1, kind=ComponentKind.CONTAINER, children=list(nodes))
    return MessagePayload("", PayloadKind.CONTAINER, "Template", [node_to_data(box, InteractiveLibrary())])


def _text_node(node_id: int, content: str) -> ComponentNode:
    return ComponentNode(id=node_id, kind=ComponentKind.TEXT_DISPLAY, content=content)


def _texts(view: AnyView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


# ------------------------------------------------------------------ filling in an embed template


def test_the_variables_are_filled_in_everywhere_in_an_embed_template() -> None:
    embed = discord.Embed(title="Hi {user.name}!", description="Welcome to {server}, {user}")
    embed.add_field(name="Where {channel}", value="{server.members} people")
    embed.set_footer(text="Footer of {user.username}")
    embed.set_author(name="Author {user.id}")
    payload = _embed_payload(embed, "Text for {user.name}")

    message = _outgoing(payload)

    assert message is not None and message.content == "Text for Yannic"
    (sent,) = message.embeds
    assert sent.title == "Hi Yannic!"
    assert sent.description == "Welcome to Clank HQ, <@5>"
    assert (sent.fields[0].name, sent.fields[0].value) == ("Where <#7>", "42 people")
    assert sent.footer.text == "Footer of yannic" and sent.author.name == "Author 5"


def test_the_stored_template_itself_stays_as_it_was_typed() -> None:
    payload = _embed_payload(discord.Embed(title="Hi {user.name}"))

    _outgoing(payload)
    _outgoing(payload)

    assert payload.data[0]["title"] == "Hi {user.name}"  # a snapshot filled in once would show the first person to everybody


def test_a_name_in_braces_that_is_no_variable_stays_as_typed() -> None:
    message = _outgoing(_embed_payload(discord.Embed(description="{usr} and {1,2} and { user }")))

    assert message is not None and message.embeds[0].description == "{usr} and {1,2} and { user }"


def test_the_answers_of_a_form_can_be_used_in_a_template() -> None:
    embed = discord.Embed(title="From {user.name}", description="{answers}")
    embed.add_field(name="First", value="{answer.1}")

    message = _outgoing(_embed_payload(embed), answers=[("Name?", "Yannic"), ("Why?", "")])

    (sent,) = message.embeds
    assert sent.description == "**Name?**\nYannic\n\n**Why?**\n—"
    assert sent.fields[0].value == "Yannic"


def test_a_variable_that_stands_for_nothing_does_not_empty_a_text() -> None:
    embed = discord.Embed(description="x")
    embed.add_field(name="Where", value="{channel}")
    payload = _embed_payload(embed)

    message = build_outgoing(payload, member=MEMBER, guild=CHANNEL.guild, channel=None)

    assert message is not None and message.embeds[0].fields[0].value == "{channel}"  # a field must not be empty


# ------------------------------------------------------------------ filling in a container template


def test_the_variables_are_filled_in_every_text_of_a_container_template() -> None:
    payload = _container_payload(
        _text_node(2, "### Hi {user.name} on {server}"), _text_node(3, "Second: {user} in {channel}")
    )

    message = _outgoing(payload)

    assert message is not None and message.view is not None
    assert _texts(message.view) == ["### Hi Yannic on Clank HQ", "Second: <@5> in <#7>"]


def test_the_descriptions_of_images_get_their_variables_too() -> None:
    thumbnail = ComponentNode(
        id=2,
        kind=ComponentKind.TEXT_DISPLAY,
        content="text",
        thumbnail_url="https://example.com/a.png",
        thumbnail_description="Picture of {user.name}",
    )
    gallery = ComponentNode(
        id=3,
        kind=ComponentKind.MEDIA_GALLERY,
        gallery_items=[GalleryItem("https://example.com/b.png", description="For {server}")],
    )

    def render(text: str) -> str:
        return render_variables(text, member=MEMBER, guild=CHANNEL.guild, channel=CHANNEL)

    fill_nodes([thumbnail, gallery], render)

    assert thumbnail.thumbnail_description == "Picture of Yannic"
    assert gallery.gallery_items[0].description == "For Clank HQ"


# ------------------------------------------------------------------ what a long answer may do to a template


def test_a_text_that_grows_past_its_limit_is_cut_short() -> None:
    embed = discord.Embed(title="t", description="d")
    embed.add_field(name="Answers", value="{answers}")

    message = _outgoing(_embed_payload(embed), answers=[("Q", "x" * 5000)])

    value = message.embeds[0].fields[0].value or ""
    assert len(value) == 1024 and value.endswith("…")


def test_all_embed_texts_together_stay_within_what_a_message_holds() -> None:
    embed = discord.Embed(title="Title", description="{answers}")
    for number in range(4):
        embed.add_field(name=f"Field {number}", value="{answers}")

    message = _outgoing(_embed_payload(embed), answers=[("Q", "x" * 5000)])

    (sent,) = message.embeds
    total = (
        len(sent.title or "")
        + len(sent.description or "")
        + sum(len(f.name or "") + len(f.value or "") for f in sent.fields)
    )
    assert total <= 6000 and all(f.value for f in sent.fields) and sent.title == "Title"


def test_all_container_texts_together_stay_within_what_a_message_holds() -> None:
    payload = _container_payload(*(_text_node(number + 2, "{answers}") for number in range(3)))

    message = _outgoing(payload, answers=[("Q", "x" * 3000)])

    assert message.view is not None
    texts = _texts(message.view)
    assert sum(len(text) for text in texts) <= 4000 and all(texts)


def test_texts_are_cut_from_the_last_one_and_keep_a_character() -> None:
    fitted = fit_texts(["aaaa", "bbbb", "cccc"], 9)
    assert sum(map(len, fitted)) == 9 and fitted[0] == "aaaa" and fitted[1] == "bbbb" and fitted[2].endswith("…")
    assert fit_texts(["abc", "def"], 2) == ["…", "…"]  # nothing less than one character is left of a text
    assert fit_texts(["abc"], 10) == ["abc"]


# ------------------------------------------------------------------ finding the variables


def test_known_and_unknown_variables_are_told_apart_once_each_in_order() -> None:
    known, unknown = find_variables(["Hi {user.name}, {server}", "{usr} {user.name} {answers} {answer.2} {answer.0} {usr}"])

    assert known == ["user.name", "server", "answers", "answer.2"]
    assert unknown == ["usr", "answer.0"]


@pytest.mark.parametrize("text", ["", "no braces", "{}", "{1,2}", "{two words}", "{ user }", "{{", "{ }"])
def test_braces_around_something_that_is_no_name_are_no_variable(text: str) -> None:
    assert find_variables([text]) == ([], [])


# ------------------------------------------------------------------ what a person who saves a template is told


def test_no_variables_means_no_notice() -> None:
    assert variables_notice(EN, ["Plain text", "with {1,2} braces"]) is None


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_known_variables_are_listed_with_where_they_are_replaced(language: SupportedLanguage) -> None:
    notice = variables_notice(language, ["Hi {user.name} on {server}"])

    assert notice is not None and not notice.warning
    assert "`{user.name}`, `{server}`" in notice.text
    assert ("Nachrichten-Aktion" if language is DE else "message action") in notice.text
    assert "builder.interactive" not in notice.text and "{variables}" not in notice.text


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_variables_that_do_not_exist_are_a_warning(language: SupportedLanguage) -> None:
    one = variables_notice(language, ["Hi {usr}"])
    several = variables_notice(language, ["Hi {usr} {name}"])

    assert one is not None and one.warning and "`{usr}`" in one.text and "`⚠️`" in one.text
    assert several is not None and several.warning and "`{usr}`, `{name}`" in several.text
    assert one.text != several.text  # singular and plural


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_both_hints_come_together_and_the_warning_wins(language: SupportedLanguage) -> None:
    notice = variables_notice(language, ["Hi {user} {usr}"])

    assert notice is not None and notice.warning
    hint, warning = notice.text.split("\n\n")  # a blank line - two line breaks - between the two
    assert "`{user}`" in hint and "`{usr}`" not in hint
    assert "`{usr}`" in warning and "`{user}`" not in warning


def test_a_single_hint_has_no_blank_line_around_it() -> None:
    for texts in (["Hi {user}"], ["Hi {usr}"]):
        notice = variables_notice(EN, texts)

        assert notice is not None and notice.text == notice.text.strip() and "\n\n" not in notice.text


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_confirmation_stands_alone_without_variables(language: SupportedLanguage) -> None:
    status = saved_status("Saved.", variables_notice(language, ["Plain text"]))

    assert status.text == "Saved." and not status.warning


@pytest.mark.parametrize(("texts", "warning"), [(["Hi {user}"], False), (["Hi {user} {usr}"], True)])
def test_the_confirmation_comes_before_the_variable_hints(texts: list[str], warning: bool) -> None:
    notice = variables_notice(EN, texts)

    status = saved_status("Saved.", notice)

    assert notice is not None
    assert status.text == f"Saved.\n\n{notice.text}" and status.warning is warning


def test_a_long_list_of_variables_is_cut_short() -> None:
    texts = [f"{{v{number}}}" for number in range(MAX_LISTED_VARIABLES + 3)]

    notice = variables_notice(EN, texts)

    assert notice is not None and notice.text.count("`{v") == MAX_LISTED_VARIABLES and "…" in notice.text


# ------------------------------------------------------------------ saving a template shows the notice


def _modal_inputs(modal: object, name: str) -> None:
    modal.name_input = SimpleNamespace(value=name)  # type: ignore[attr-defined]
    modal.icon_input = SimpleNamespace(value="")  # type: ignore[attr-defined]


def _status_text(interaction: object) -> str:
    """The text of the status box a container builder shows after saving a template (the one that names the template)."""
    view = shown_view(interaction)  # type: ignore[arg-type]
    return next(
        child.content
        for child in only(TextDisplay, view.walk_children())
        if "`Welcome`" in child.content or "`Plain`" in child.content
    )


@pytest.mark.parametrize(("description", "expected"), [("Hi {user.name}", "`{user.name}`"), ("Hi {usr}", "`{usr}`")])
async def test_saving_an_embed_template_with_variables_says_so(
    monkeypatch: pytest.MonkeyPatch, description: str, expected: str
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "load_user_templates", AsyncMock(return_value=[]))
    session = embed_session()
    session.embeds[0].description = description
    modal = embed_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Welcome")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    embeds = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert len(embeds) == 2 and expected in embeds[1].description
    assert "Welcome" in embeds[1].description.split("\n\n")[0]  # the confirmation comes first, then the hint
    assert (embeds[1].colour == discord.Colour.orange()) is (expected == "`{usr}`")


async def test_saving_an_embed_template_without_variables_only_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "load_user_templates", AsyncMock(return_value=[]))
    session = embed_session()
    session.embeds[0].description = "Plain text"
    modal = embed_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Plain")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    embeds = interaction.response.edit_message.await_args_list[-1].kwargs["embeds"]
    assert len(embeds) == 2 and "Plain" in embeds[1].description and "\n\n" not in embeds[1].description
    assert embeds[1].colour == discord.Colour.green()


async def test_the_text_of_the_message_counts_for_an_embed_template(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "load_user_templates", AsyncMock(return_value=[]))
    session = embed_session()
    session.content = "Hello {user}"
    session.embeds[0].description = "Plain text"
    modal = embed_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Greeting")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    assert "`{user}`" in interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][1].description


@pytest.mark.parametrize(("content", "expected"), [("Hi {user.name}", "`{user.name}`"), ("Hi {usr}", "`{usr}`")])
async def test_saving_a_container_template_with_variables_says_so(
    monkeypatch: pytest.MonkeyPatch, content: str, expected: str
) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_save, "load_user_templates", AsyncMock(return_value=[]))
    session = container_session()
    session.components.append(_text_node(session.new_id(), content))
    modal = container_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Welcome")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    status = _status_text(interaction)
    confirmation, _, hint = status.partition("\n\n")  # the confirmation comes first, a blank line, then the hint
    assert "Welcome" in confirmation and expected in hint


async def test_saving_a_container_template_without_variables_only_confirms(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(container_save, "load_user_templates", AsyncMock(return_value=[]))
    session = container_session()
    session.components.append(_text_node(session.new_id(), "Plain text"))
    modal = container_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Plain")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    status = _status_text(interaction)
    assert "Plain" in status and "\n\n" not in status
    assert "Nachrichten-Aktion" not in status and "message action" not in status


async def test_both_hints_of_a_saved_template_are_set_apart_by_a_blank_line(monkeypatch: pytest.MonkeyPatch) -> None:
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "save_user_template", AsyncMock())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(embed_save, "load_user_templates", AsyncMock(return_value=[]))
    session = embed_session()
    session.embeds[0].description = "Hi {user} {usr}"
    modal = embed_save.SaveTemplateModal(session)
    _modal_inputs(modal, "Both")
    interaction = make_interaction()

    await modal.on_submit(interaction)

    confirmation, hint, warning = (
        interaction.response.edit_message.await_args_list[-1].kwargs["embeds"][1].description.split("\n\n")
    )
    assert "Both" in confirmation and "`{user}`" in hint and "`{usr}`" in warning

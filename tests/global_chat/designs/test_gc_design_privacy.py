import pytest
from discord import Embed

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.renderer import compose_custom
from features.global_chat.designs.registry import render_message
from features.global_chat.designs.shared import GALLERY_URL
from features.global_chat.message_flow.model import ChatAuthor
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.design_support import chat_message

ENGLISH = SupportedLanguage.ENGLISH
PROFILE = "https://discord.com/users/5"
BUILT_IN = (
    MessageDesign.CONTAINER,
    MessageDesign.CONTAINER_COMPACT,
    MessageDesign.CLASSIC,
    MessageDesign.CLASSIC_COMPACT,
    MessageDesign.PLAIN,
)
PICTURES = ("https://cdn/1.png", "https://cdn/2.png")
# every way a template can name the profile of the author
EVERY_LINK = (
    "{user} | {user.profile} | [mine]({user.profile}) | [built](https://discord.com/users/{user.id}) | "
    "<https://discord.com/users/{user.id}> <{user.profile}> [[deep] words]({user.profile})\n{message}"
)


def _author(*, nicknamed: bool = True, profile_link: bool = False) -> ChatAuthor:
    return ChatAuthor(5, "Nick Name", "https://cdn/alice.png", "alice_01", nicknamed=nicknamed, profile_link=profile_link)


def _everything(outgoing: OutgoingMessage) -> str:
    """Every text and address of a message that is sent."""
    found: list[str] = [outgoing.content or "", outgoing.username or ""]
    found.extend(str(embed.to_dict()) for embed in outgoing.embeds)
    if outgoing.view is not None:
        found.append(str(outgoing.view.to_components()))
    return "\n".join(found)


def _embeds_of(template: CustomTemplate, author: ChatAuthor, **fields: object) -> tuple[Embed, ...]:
    return compose_custom(chat_message(author=author, **fields), ENGLISH, template).embeds


@pytest.mark.parametrize("design", BUILT_IN)
def test_every_design_shows_the_nickname_and_still_says_the_account(design: MessageDesign) -> None:
    shown = _everything(render_message(design, chat_message(author=_author(profile_link=True)), ENGLISH))

    assert "Nick Name" in shown and "alice_01" in shown and PROFILE in shown


@pytest.mark.parametrize("design", BUILT_IN)
def test_no_design_links_a_profile_that_is_not_to_be_linked(design: MessageDesign) -> None:
    message = chat_message(author=_author(), media_urls=PICTURES)

    shown = _everything(render_message(design, message, ENGLISH))

    assert "discord.com/users" not in shown and "Nick Name" in shown and "alice_01" in shown


def test_a_classic_message_keeps_its_gallery_with_the_website_of_the_bot_as_its_address() -> None:
    message = chat_message(author=_author(), media_urls=PICTURES)

    main, second = render_message(MessageDesign.CLASSIC, message, ENGLISH).embeds

    assert main.title is not None and main.url == second.url == GALLERY_URL == "https://clank.dev"
    assert (main.image.url, second.image.url) == PICTURES


def test_one_picture_stays_in_the_classic_message_and_nothing_is_linked() -> None:
    message = chat_message(author=_author(), media_urls=PICTURES[:1])

    (main,) = render_message(MessageDesign.CLASSIC, message, ENGLISH).embeds

    assert main.url is None and main.image.url == PICTURES[0]


def test_the_compact_classic_message_keeps_its_pictures_as_one_gallery() -> None:
    message = chat_message(author=_author(), media_urls=PICTURES)

    main, second = render_message(MessageDesign.CLASSIC_COMPACT, message, ENGLISH).embeds

    # (it has no title, so the address of the gallery leads nowhere it could be clicked)
    assert main.url == second.url == GALLERY_URL and main.author.url is None
    assert (main.image.url, second.image.url) == PICTURES


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
def test_the_example_templates_follow_the_choice_too(kind: PayloadKind, language: SupportedLanguage) -> None:
    message = chat_message(author=_author(), media_urls=PICTURES)

    shown = _everything(compose_custom(message, language, example_template(kind, language)))

    assert "discord.com/users" not in shown and "Nick Name" in shown and "alice_01" in shown


def _template(kind: PayloadKind) -> CustomTemplate:
    """A template that names the profile in every way, in a text."""
    text: dict[str, object] = {"kind": "text_display", "content": EVERY_LINK}
    embed: dict[str, object] = {"description": EVERY_LINK}
    return CustomTemplate.of(kind, "", [text if kind is PayloadKind.CONTAINER else embed])


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
def test_a_template_loses_its_profile_links_but_keeps_their_words(kind: PayloadKind) -> None:
    shown = _everything(compose_custom(chat_message(author=_author()), ENGLISH, _template(kind)))

    assert "@Nick Name" in shown and "mine" in shown and "built" in shown
    assert "[deep] words" in shown  # (brackets inside the words of a link stay as they are)
    assert "discord.com/users" not in shown and "<@5>" not in shown and "]()" not in shown and "<>" not in shown


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
@pytest.mark.parametrize("nicknamed", [False, True])
def test_a_mention_shows_the_discord_name_so_a_nickname_replaces_it(kind: PayloadKind, nicknamed: bool) -> None:
    message = chat_message(author=_author(nicknamed=nicknamed, profile_link=True))

    shown = _everything(compose_custom(message, ENGLISH, _template(kind)))

    assert ("@Nick Name" in shown) is nicknamed and ("<@5>" in shown) is not nicknamed
    assert f"[mine]({PROFILE})" in shown and f"[built]({PROFILE})" in shown


@pytest.mark.parametrize("linked", [False, True])
def test_the_addresses_of_an_embed_follow_the_choice(linked: bool) -> None:
    embed: dict[str, object] = {
        "title": "t",
        "url": "https://discord.com/users/{user.id}",
        "author": {"name": "a", "url": "{user.profile}"},
        "description": "{message}",
    }
    template = CustomTemplate.of(PayloadKind.EMBED, "", [embed])

    (shown,) = _embeds_of(template, _author(profile_link=linked))

    assert (shown.url, shown.author.url) == ((PROFILE, PROFILE) if linked else (None, None))


def _embed_with(**keys: str) -> CustomTemplate:
    """A template of one embed that shows the message and has `keys` besides."""
    embed: dict[str, object] = {"description": "{message}"}
    embed.update(keys)
    return CustomTemplate.of(PayloadKind.EMBED, "", [embed])


def test_the_pictures_of_an_embed_template_do_not_link_the_profile() -> None:
    titled = _embed_with(title="t")
    untitled = _embed_with()
    addressed = _embed_with(title="t", url="https://example.org")

    for template in (titled, untitled):
        main, second = _embeds_of(template, _author(), media_urls=PICTURES)
        assert main.url == second.url == GALLERY_URL

    main, second = _embeds_of(addressed, _author(), media_urls=PICTURES)
    assert main.url == second.url == "https://example.org"  # (the address the template has is kept)

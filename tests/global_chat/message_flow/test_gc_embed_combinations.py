from itertools import product
from typing import Any, cast

import pytest

from core.discord_api.limits import MAX_EMBED_COUNT, MAX_EMBED_DESCRIPTION, MAX_EMBED_FIELD_VALUE, MAX_EMBED_GLOBAL_TEXT
from core.enums.language import SupportedLanguage
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import EMBED_GALLERY_MAX, LINK_MAX_CARDS, MEDIA_MAX_FILES
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, InviteCard, LinkCard, ReplyPreview
from features.global_chat.message_flow.render import render_user_message

PROFILE = "https://discord.com/users/5"
THUMBNAIL = "https://i.ytimg.com/vi/abc/maxresdefault.jpg"


def _png(number: int) -> OutgoingFile:
    return OutgoingFile(f"media-{number}.png", b"x")


UPLOADS: dict[str, tuple[OutgoingFile, ...]] = {
    "none": (),
    "one": (_png(1),),
    "two": (_png(1), _png(2)),
    "all": tuple(_png(number) for number in range(1, MEDIA_MAX_FILES + 1)),
    "mixed": (OutgoingFile("SPOILER_media-1.png", b"x"), OutgoingFile("media-2.mp4", b"x"), _png(3), _png(4)),
}
LINK_MEDIA: dict[str, tuple[str, ...]] = {
    "none": (),
    "sticker": ("https://cdn.discordapp.com/stickers/1.png",),
    "gifs": ("https://x.example/a.gif", "https://x.example/b.gif", "https://x.example/c.png"),
}
LONG_TITLE = "t" * 400
CARDS: dict[str, tuple[Any, ...]] = {
    "none": (),
    "video": (LinkCard("https://www.youtube.com/watch?v=abc", LONG_TITLE, "youtube", THUMBNAIL, True),),
    "three": tuple(LinkCard(f"https://example.com/{'a' * 300}{n}", LONG_TITLE, "link") for n in range(LINK_MAX_CARDS)),
    "too many": tuple(
        LinkCard(f"https://example.com/{n}", LONG_TITLE, "github", f"https://x.example/{n}.jpg") for n in range(6)
    ),
}
INVITES: dict[str, tuple[Any, ...]] = {
    "none": (),
    "some": tuple(InviteCard(f"https://discord.gg/code{n}", "n" * 300, 1000, 100) for n in range(5)),
}
TEXTS: dict[str, tuple[str, ReplyPreview | None]] = {
    "empty": ("", None),
    "long with quote": ("x" * 1000, ReplyPreview("B" * 40, "y" * 120)),
}


def _message(uploads: str, link_media: str, cards: str, invites: str, text: str) -> ChatMessage:
    content, reply = TEXTS[text]
    return ChatMessage(
        1,
        ChatAuthor(5, "A" * 32, "https://cdn/alice.png", "a" * 32),
        content,
        ServerStats(1, "S" * 300, "https://cdn/i.png", 1_000_000, 100_000, None),
        "https://discord.gg/abc",
        files=UPLOADS[uploads],
        media_urls=LINK_MEDIA[link_media],
        reply=reply,
        cards=(*CARDS[cards], *INVITES[invites]),
        bot_invite_url="https://discord.com/oauth2/authorize?client_id="
        + "9" * 18
        + "&permissions="
        + "1" * 14
        + "&scope=bot",
    )


COMBINATIONS = list(product(UPLOADS, LINK_MEDIA, CARDS, INVITES, TEXTS))


@pytest.mark.parametrize("language", [SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH])
def test_nothing_that_can_be_in_a_message_gets_in_the_way_of_anything_else(language: SupportedLanguage) -> None:
    for combination in COMBINATIONS:
        message = _message(*combination)
        outgoing = render_user_message(message, language)
        embeds = [cast(dict[str, Any], embed.to_dict()) for embed in outgoing.embeds]
        main, rest = embeds[0], embeds[1:]
        where = f"{combination}"

        # what Discord allows of a message
        assert len(embeds) <= MAX_EMBED_COUNT, where
        assert sum(len(embed) for embed in outgoing.embeds) <= MAX_EMBED_GLOBAL_TEXT, where
        assert len(main.get("description", "")) <= MAX_EMBED_DESCRIPTION, where
        fields = main["fields"]
        assert len(fields) == 1 + (message.reply is not None), where  # (the answer, then the links)
        assert all(len(field["value"]) <= MAX_EMBED_FIELD_VALUE and len(field["name"]) <= 256 for field in fields), where
        assert outgoing.files == message.files, where  # (every file is uploaded, whether it is shown in the embed or not)

        # the links and invites: one field, at most so many blocks, and no embed of their own (the others are pictures)
        assert fields[-1]["value"].count("**› ") <= LINK_MAX_CARDS, where
        assert all("image" in embed for embed in rest), where

        # the pictures: the main embed and the embeds with the same address (Discord draws them as one gallery), not more
        # than a gallery shows, and the user's own pictures first
        gallery = [main, *(embed for embed in rest if "image" in embed)] if "image" in main else []
        shown = [embed["image"]["url"] for embed in gallery]
        assert len(shown) <= EMBED_GALLERY_MAX, where
        assert all(embed["url"] == PROFILE for embed in gallery), where
        own = [
            f"attachment://{file.filename}"
            for file in message.files
            if file.filename.endswith(".png") and "SPOILER" not in file.filename
        ]
        assert shown[: len(own)] == own[:EMBED_GALLERY_MAX], where
        shared = [
            *(card for card in message.cards if isinstance(card, LinkCard)),
            *(card for card in message.cards if isinstance(card, InviteCard)),
        ][:LINK_MAX_CARDS]
        link_cards = [card for card in shared if isinstance(card, LinkCard)]
        available = len(own) + len(message.media_urls) + sum(1 for card in link_cards if card.image_url)
        assert len(shown) == min(EMBED_GALLERY_MAX, available), where
        uploaded = {file.filename for file in message.files}
        assert all(url.removeprefix("attachment://") in uploaded for url in shown if url.startswith("attachment://")), where

import re
from types import SimpleNamespace
from typing import Any

import pytest

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.sanitize import (
    ZERO_WIDTH_SPACE,
    break_masked_links,
    excerpt,
    message_text,
    neutralise_mentions,
    present,
    safe_text,
    shorten,
)
from features.global_chat.common.stats import ServerStats
from features.global_chat.config import (
    EMBED_FOOTER_NAME_LIMIT,
    LINK_TITLE_MAX_CHARS,
    SERVER_COOLDOWN_SECONDS,
    USER_COOLDOWN_SECONDS,
)
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage, InviteCard, LinkCard, ReplyPreview

# noinspection PyProtectedMember
from features.global_chat.message_flow.render import (
    _fit,
    is_picture,
    link_blocks,
    plain_title,
    render_user_message,
    reply_field,
    server_footer,
)
from features.global_chat.safety import cooldown
from features.global_chat.safety.cooldown import KeyedCooldown, MessageCooldowns
from tests.global_chat.queue_support import ManualClock

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


#
#                                       COOLDOWNS
#


def test_a_key_waits_until_its_cooldown_is_over() -> None:
    clock = ManualClock()
    waiting = KeyedCooldown(3.0, clock)

    assert waiting.remaining(1) == 0.0
    waiting.start(1)
    clock.advance(1)
    assert waiting.remaining(1) == pytest.approx(2.0)
    assert waiting.remaining(2) == 0.0
    clock.advance(2)
    assert waiting.remaining(1) == 0.0


# noinspection PyUnresolvedReferences
def test_a_cooldown_can_be_started_for_another_time_and_forgets_what_ran_out(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = ManualClock()
    waiting = KeyedCooldown(3.0, clock)
    waiting.start(1, 10.0)
    waiting.start(2)
    assert len(waiting) == 2

    clock.advance(5)
    waiting.prune()

    assert len(waiting) == 1
    assert waiting.remaining(1) == pytest.approx(5.0)

    monkeypatch.setattr(cooldown, "COOLDOWN_PRUNE_EVERY", 2)
    waiting.start(3, 1.0)
    clock.advance(2)
    waiting.remaining(1)
    waiting.remaining(1)  # the second check cleans up
    assert len(waiting) == 1


def test_a_message_passes_when_neither_the_user_nor_the_server_waits_and_then_both_wait() -> None:
    clock = ManualClock()
    cooldowns = MessageCooldowns(3.0, 1.0, clock)

    assert cooldowns.acquire(user_id=1, guild_id=10) == 0.0
    assert cooldowns.acquire(user_id=2, guild_id=10) == pytest.approx(1.0)  # another user of the same server
    assert cooldowns.acquire(user_id=1, guild_id=20) == pytest.approx(3.0)  # the same user on another server

    clock.advance(1)
    assert cooldowns.acquire(user_id=2, guild_id=10) == 0.0
    clock.advance(2)
    assert cooldowns.acquire(user_id=1, guild_id=20) == 0.0


def test_a_message_that_has_to_wait_starts_no_cooldown() -> None:
    clock = ManualClock()
    cooldowns = MessageCooldowns(3.0, 1.0, clock)
    cooldowns.acquire(1, 10)

    assert cooldowns.acquire(2, 10) > 0  # the server waits
    clock.advance(1)

    assert cooldowns.acquire(3, 10) == 0.0  # user 2 did not start a cooldown for the server by being refused


def test_a_rank_shortens_the_cooldown_of_the_user_and_the_team_has_none() -> None:
    clock = ManualClock()
    cooldowns = MessageCooldowns(10.0, 0.0, clock)

    cooldowns.acquire(1, 10, user_factor=0.5)
    assert cooldowns.acquire(1, 10) == pytest.approx(5.0)

    assert cooldowns.acquire(1, 10, exempt=True) == 0.0
    assert cooldowns.users.remaining(1) == pytest.approx(5.0)  # being exempt starts and changes nothing


def test_the_cooldowns_use_the_values_of_the_config_by_default() -> None:
    cooldowns = MessageCooldowns()

    assert (cooldowns.users.seconds, cooldowns.servers.seconds) == (
        USER_COOLDOWN_SECONDS,
        SERVER_COOLDOWN_SECONDS,
    )


#
#                                       SANITIZING
#


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("hi @everyone and @here", f"hi @{ZERO_WIDTH_SPACE}everyone and @{ZERO_WIDTH_SPACE}here"),
        ("@Everyone @HERE @EveryOne", f"@{ZERO_WIDTH_SPACE}Everyone @{ZERO_WIDTH_SPACE}HERE @{ZERO_WIDTH_SPACE}EveryOne"),
        ("<@123> <@!456> hello", "@user @user hello"),
        ("<@&789> <#42>", "@role #channel"),
        ("plain text", "plain text"),
    ],
)
def test_pings_and_mentions_other_servers_cannot_resolve_are_taken_out(raw: str, expected: str) -> None:
    assert neutralise_mentions(raw) == expected


def test_the_text_of_a_message_is_resolved_by_discord_and_then_made_harmless() -> None:
    message: Any = SimpleNamespace(clean_content="  @Bob look at <@999> and @everyone  ")

    assert message_text(message) == f"@Bob look at @user and @{ZERO_WIDTH_SPACE}everyone"


def test_a_text_is_shortened_with_an_ellipsis_only_when_it_is_too_long() -> None:
    assert shorten("short", 10) == "short"
    assert shorten("a long text", 6) == "a lon…"
    assert shorten("anything", 0) == "…"


def test_only_the_values_that_are_there_are_kept_in_their_order() -> None:
    assert present(["a", None, "", "b"]) == ["a", "b"]
    assert present(url for url in (None, "https://example.com/a.png")) == ["https://example.com/a.png"]
    assert present([]) == []


@pytest.mark.parametrize(
    ("text", "safe"),
    [
        ("[Steam](https://other.example)", f"[Steam]{ZERO_WIDTH_SPACE}(https://other.example)"),
        ("[Steam] (https://other.example)", f"[Steam] {ZERO_WIDTH_SPACE}(https://other.example)"),
        ("[Steam](<https://other.example>)", f"[Steam]{ZERO_WIDTH_SPACE}(<https://other.example>)"),
        ('[a](https://x.example "hover") and [b](https://y.example)', None),
        ("a plain https://example.com/path_(x) link", "a plain https://example.com/path_(x) link"),
        ("[Bild] and (text) and [1]", "[Bild] and (text) and [1]"),
        ("nothing here", "nothing here"),
    ],
)
def test_nobody_can_write_a_link_with_a_text_of_their_own(text: str, safe: str | None) -> None:
    result = break_masked_links(text)

    if safe is not None:
        assert result == safe
    assert "](" not in result and not re.search(r"]\s+\(", result)  # (the two characters that make a link are apart)
    assert result.replace(ZERO_WIDTH_SPACE, "") == text


def test_the_text_of_a_message_has_no_ping_no_unknown_mention_and_no_link_of_its_own() -> None:
    message: Any = SimpleNamespace(clean_content="  @everyone [Steam](https://other.example) <@5>  ")

    assert message_text(message) == f"@{ZERO_WIDTH_SPACE}everyone [Steam]{ZERO_WIDTH_SPACE}(https://other.example) @user"
    assert safe_text("  [a](b)  ") == f"[a]{ZERO_WIDTH_SPACE}(b)"


def test_the_quote_of_a_reply_is_one_plain_short_line() -> None:
    text = "**Look** at https://example.com/page this <@1> `code` > quote\nsecond line"

    assert excerpt(text) == "Look at this @user code quote"
    assert excerpt("\n\n  first real line  \nsecond") == "first real line"
    assert excerpt("") == ""
    assert excerpt("x" * 300, 20) == "x" * 19 + "…"


#
#                                       RENDERING
#


def _stats(*, icon: str | None = "https://cdn/icon.png", bots: int | None = 3) -> ServerStats:
    return ServerStats(1, "Cool *Server*", icon, 1234, bots, None)


def _message(**fields: Any) -> ChatMessage:
    values: dict[str, Any] = {
        "message_id": 1,
        "author": ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01"),
        "content": "Hello world",
        "origin": _stats(),
        "invite_url": "https://discord.gg/abc",
        "bot_invite_url": "https://discord.com/oauth2/authorize?client_id=9",
    }
    values.update(fields)
    return ChatMessage(**values)


def _embeds(**fields: Any) -> list[Any]:
    return [embed.to_dict() for embed in render_user_message(_message(**fields), ENGLISH).embeds]


def test_the_footer_names_the_server_with_its_members_and_bots_in_the_language_of_the_receiver() -> None:
    assert server_footer(_stats(), ENGLISH) == "Cool *Server* (👥1,234 - 🤖3)"
    assert server_footer(_stats(bots=1), GERMAN) == "Cool *Server* (👥1.234 - 🤖1)"
    assert server_footer(_stats(bots=None), GERMAN) == "Cool *Server* (👥1.234)"  # the bot count is left out while unknown
    long_name = ServerStats(1, "n" * 300, None, 5, None, None)
    assert server_footer(long_name, ENGLISH) == "n" * (EMBED_FOOTER_NAME_LIMIT - 1) + "… (👥5)"


def test_the_answer_to_a_message_is_a_field_with_a_title_that_says_whom_and_the_quote_as_its_text() -> None:
    assert reply_field(ReplyPreview("Bob", "see you"), ENGLISH) == ("`↪️` › Reply to Bob", "> see you")
    assert reply_field(ReplyPreview("Bob", "see you"), GERMAN) == ("`↪️` › Antwort an Bob", "> see you")
    assert reply_field(ReplyPreview("Bob", "", "image"), ENGLISH) == ("`↪️` › Reply to Bob", "> [image]")
    assert reply_field(ReplyPreview("Bob", "", "attachment"), GERMAN) == ("`↪️` › Antwort an Bob", "> [Anhang]")
    assert reply_field(ReplyPreview("Bob", ""), ENGLISH) == ("`↪️` › Reply to Bob", "> …")
    assert reply_field(ReplyPreview(None, "lost"), GERMAN) == (
        translate(GERMAN, "global_chat.message.reply.title_gone"),
        translate(GERMAN, "global_chat.message.reply.gone"),
    )


def test_the_name_and_the_quote_of_an_answer_cannot_format_the_field() -> None:
    title, value = reply_field(
        ReplyPreview("**Bob**](https://x.example) ||x|| <@&1>", "see [here](https://y.example) ~~x~~ ||y||"), ENGLISH
    )

    assert title == "`↪️` › Reply to ∗∗Bob∗∗)(https://x.example) |\u200b|x|\u200b| ‹@&1›"
    assert "](" not in value and "||" not in value and "~~" not in value and "\\" not in value + title
    assert len(title) < 256 and value.startswith("> ")
    long_title, long_value = reply_field(ReplyPreview("n" * 300, "q" * 400), ENGLISH)
    assert len(long_title) <= 100 and len(long_value) <= 160


def test_what_makes_a_text_plain_does_not_take_the_mark_away_that_makes_everyone_no_ping() -> None:
    no_ping = f"@{ZERO_WIDTH_SPACE}"

    title, value = reply_field(ReplyPreview("@everyone", excerpt("@everyone and @HERE")), ENGLISH)

    assert title.endswith(f" {no_ping}everyone") and value == f"> {no_ping}everyone and {no_ping}HERE"
    assert plain_title("@here") == f"{no_ping}here"
    (data,) = _embeds(
        author=ChatAuthor(5, "@everyone <@&7>", None), origin=ServerStats(1, "@here <@3>", None, 5, None, None)
    )
    assert data["title"] == f"`👤` › {no_ping}everyone @role"  # (the name of the author)
    assert data["footer"]["text"] == f"{no_ping}here @user (👥5)"  # (the name of the server)
    assert data["fields"][0]["value"].endswith(f"Message sent by `{no_ping}everyone @role`")  # (no account name: the name)


def test_a_message_is_an_embed_with_the_user_as_title_the_server_in_the_footer_and_the_links_below() -> None:
    outgoing = render_user_message(_message(), ENGLISH)

    # the webhook keeps its own name and picture
    assert (outgoing.content, outgoing.view, outgoing.username, outgoing.avatar_url, outgoing.files) == (
        None,
        None,
        None,
        None,
        (),
    )
    (embed,) = outgoing.embeds
    assert embed.to_dict() == {
        "type": "rich",
        "flags": 0,
        "title": "`👤` › Alice",
        "url": "https://discord.com/users/5",
        "description": "Hello world",
        "color": 0x778CA3,
        "thumbnail": {"url": "https://cdn/alice.png"},
        "author": {"name": "Rangname 🗴 Level - 5", "icon_url": "https://i.imgur.com/eE65hzq.png"},  # placeholder values
        "footer": {"text": "Cool *Server* (👥1,234 - 🤖3)", "icon_url": "https://cdn/icon.png"},
        "fields": [
            {
                "name": "\u2800\u2800",
                "value": "[`🔩` Bot Invite](https://discord.com/oauth2/authorize?client_id=9) "
                "[`📍` Join Server](https://discord.gg/abc)\n-# › Message sent by `alice_01`",  # right below the links
                "inline": False,
            }
        ],
    }
    german = render_user_message(_message(), GERMAN).embeds[0].to_dict()
    assert german["fields"][0]["value"].endswith("\n-# › Nachricht gesendet von `alice_01`")
    assert german["author"]["name"] == "Rangname 🗴 Level - 5"
    assert german["footer"]["text"] == "Cool *Server* (👥1.234 - 🤖3)"


def test_a_message_without_avatar_server_invites_or_account_name_is_just_the_text() -> None:
    (data,) = _embeds(author=ChatAuthor(5, "Al*ice`", None), origin=None, invite_url=None, bot_invite_url=None, content="Hi")

    assert data["title"] == "`👤` › Al\\*ice\\`"  # the name cannot format the title
    assert not {"thumbnail", "footer"} & data.keys()
    (sent_by,) = data["fields"]  # no links: only the line that says who sent it
    assert sent_by["value"] == "-# › Message sent by `Al*ice'`"  # the name of the user stands in; no backtick ends the code

    (without_icon,) = _embeds(origin=_stats(icon=None), invite_url=None)
    assert without_icon["footer"] == {"text": "Cool *Server* (👥1,234 - 🤖3)"}
    assert without_icon["fields"][0]["value"].startswith("[`🔩` Bot Invite]")
    assert "Join Server" not in without_icon["fields"][0]["value"]

    (only_server,) = _embeds(bot_invite_url=None)
    assert only_server["fields"][0]["value"] == "[`📍` Join Server](https://discord.gg/abc)\n-# › Message sent by `alice_01`"


def test_pictures_are_shown_inside_the_embed_up_to_the_gallery_limit_and_the_rest_stays_an_attachment() -> None:
    files = tuple(OutgoingFile(f"f{number}.png", b"x") for number in range(8))
    urls = ("https://tenor.example/a.gif", "https://tenor.example/b.gif")

    outgoing = render_user_message(_message(content="", files=files, media_urls=urls), ENGLISH)

    assert outgoing.files == files  # all of them are uploaded
    main, *more = (embed.to_dict() for embed in outgoing.embeds)
    assert main["description"] == "_Images attached.._"  # no text: it says what there is instead
    assert main["image"] == {"url": "attachment://f0.png"}
    assert [(data["url"], data["image"]["url"]) for data in more] == [
        ("https://discord.com/users/5", "attachment://f1.png"),  # the same address: Discord draws them as one gallery
        ("https://discord.com/users/5", "attachment://f2.png"),
        ("https://discord.com/users/5", "attachment://f3.png"),
    ]


def test_a_message_without_text_says_in_italics_what_was_attached() -> None:
    picture, video = OutgoingFile("media-1.png", b"x"), OutgoingFile("media-2.mp4", b"x")
    spoiler = OutgoingFile("SPOILER_media-3.jpg", b"x")

    def note(language: SupportedLanguage = ENGLISH, **fields: Any) -> str:
        message = _message(content="", **fields)
        return render_user_message(message, language).embeds[0].description or ""

    assert note(files=(picture,)) == "_Image attached.._"
    assert note(GERMAN, files=(picture,)) == "_Bild angehangen.._"
    assert note(GERMAN, files=(picture, spoiler)) == "_Bilder angehangen.._"
    assert note(GERMAN, media_urls=("https://cdn/sticker.png",)) == "_Bild angehangen.._"  # a sticker or a GIF is a picture
    assert note(GERMAN, files=(video,)) == "_Video angehangen.._"
    assert note(ENGLISH, files=(video, video)) == "_Videos attached.._"
    assert note(GERMAN, files=(picture, video)) == "_Dateien angehangen.._"
    assert note(ENGLISH, media_urls=("attachment://media-4.mp4",), files=(picture,)) == "_Files attached.._"  # (an edit)
    # a text that is there is never replaced
    assert note(files=(picture,), reply=ReplyPreview("Bob", "hi")) == "_Image attached.._\n\u2800"  # (the answer is a field)
    with_text = render_user_message(_message(content="look", files=(picture,)), ENGLISH).embeds[0].description
    assert with_text == "look"


def test_videos_and_spoilers_are_no_pictures_and_stay_attachments() -> None:
    files = (OutgoingFile("SPOILER_media-1.png", b"x"), OutgoingFile("media-2.mp4", b"x"), OutgoingFile("media-3.png", b"x"))
    urls = ("https://cdn.example/clip.mp4", "https://cdn.example/sticker")

    outgoing = render_user_message(_message(files=files, media_urls=urls), ENGLISH)

    main, extra = (embed.to_dict() for embed in outgoing.embeds)
    assert main["image"]["url"] == "attachment://media-3.png"
    assert extra["image"]["url"] == "https://cdn.example/sticker"
    assert [
        is_picture(item)
        for item in ("attachment://a.JPG", "attachment://a.avif", "attachment://a.webm", "https://x.example/a.MOV?x=1")
    ] == [True, True, False, False]


def test_an_answer_has_its_own_field_above_the_links_and_the_text_stays_the_text() -> None:
    (data,) = _embeds(reply=ReplyPreview("Bob", "hi"))

    assert data["description"] == "Hello world\n\u2800"  # (a blank line between the text and the field of the answer)
    reply, links = data["fields"]
    assert (reply["name"], reply["value"], reply["inline"]) == ("`↪️` › Reply to Bob", "> hi", False)
    assert links["value"].endswith("`alice_01`")  # (the field of the links is the last one)


def _field(**fields: Any) -> str:
    (data,) = _embeds(**fields)
    return data["fields"][0]["value"]


SENT_BY = "-# › Nachricht gesendet von `alice_01`"


def _value(language: SupportedLanguage, **fields: Any) -> str:
    value = render_user_message(_message(**fields), language).embeds[0].fields[0].value
    assert value is not None
    return value


def test_what_was_shared_stands_in_the_field_above_the_links_and_the_sender_with_a_blank_line_between() -> None:
    cards = (
        LinkCard("https://example.com/p", "A *great* page", "link"),
        LinkCard("https://www.youtube.com/watch?v=abc", "Never Gonna Give You Up", "youtube"),
    )
    (data,) = (embed.to_dict() for embed in render_user_message(_message(cards=cards), GERMAN).embeds)

    (field,) = data["fields"]
    first_header, first_link, blank, second_header, second_link, blank_two, links, sent_by = field["value"].split("\n")
    assert (first_header, first_link) == ("`🔗` **› Link geteilt!**", "[A ∗great∗ page](https://example.com/p)")
    assert (second_header, second_link) == (
        "`📺` **› YouTube-Video geteilt!**",
        "[Never Gonna Give You Up](https://www.youtube.com/watch?v=abc)",
    )
    assert blank == "" and blank_two == ""  # (a blank line below every block, the last one above the links)
    assert links.startswith("[`🔩` Bot-Invite](") and sent_by == SENT_BY
    assert len(field["value"]) <= 1024
    assert "A *great*" not in str(data.get("title"))  # nothing of it is an embed of its own


def test_the_title_of_a_page_is_cut_when_it_is_long_and_cannot_break_the_link() -> None:
    card = LinkCard("https://example.com/a(b)", "x[" * 400 + " [end]", "github")

    value = _field(cards=(card,), bot_invite_url=None, invite_url=None)

    header, link, blank, sent_by = value.split("\n")
    assert (header, blank, sent_by) == ("`💻` **› GitHub Link Shared!**", "", "-# › Message sent by `alice_01`")
    assert link.startswith("[x(x(") and link.endswith("…](https://example.com/a%28b%29)")  # (no bracket ends the link)
    assert "\\" not in link  # a backslash would be shown as it is
    assert len(value) <= 1024
    assert link.index("](") <= LINK_TITLE_MAX_CHARS + 2  # (the title is no longer than that, whatever room there is)


@pytest.mark.parametrize(
    ("title", "shown"),
    [
        ("Title | Site ~ x", "Title | Site ~ x"),  # (one of them is plain text)
        ("a ~~b~~ ||c||", "a ~\u200b~b~\u200b~ |\u200b|c|\u200b|"),
        ("a ~~~ b", "a ~\u200b~\u200b~ b"),
        ("5 * 3 *bold* **b**", "5 ∗ 3 ∗bold∗ ∗∗b∗∗"),
        ("snake_case _lead_ __dbl__ tail_", "snake_case ＿lead＿ ＿＿dbl＿＿ tail＿"),
        ("[end] `code` C:\\path", "(end) 'code' C:＼path"),
        ("  many   spaces\nand a line ", "many spaces and a line"),
        ("<@&123> <#5> <:emoji:123> <t:1>", "‹@&123› ‹#5› ‹:emoji:123› ‹t:1›"),  # (no mention, emoji or timestamp)
        ("abc\u202edef.gpj\u202c", "abcdef.gpj"),  # (no mark that turns the text around)
        ("a\x00b\x07c\u200bd\ufeffe\u00adf", "abcdef"),  # (no control or zero width character)
        ("family 👨\u200d👩\u200d👧", "family 👨\u200d👩\u200d👧"),  # (the joiner of an emoji stays)
    ],
)
def test_the_title_of_a_page_has_no_backslash_and_nothing_that_formats_it(title: str, shown: str) -> None:
    assert plain_title(title) == shown
    assert "\\" not in plain_title(title)


@pytest.mark.parametrize(
    "title",
    [
        "Nice](https://evil.example) [click here",
        'x](https://evil.example "title")',
        "\\](https://evil.example)",
        "line one\n# Heading\n> quote\n- list",
        "[[[[ ]]]] \\\\ ((( )))",
        "abc\u202edef.gpj",
        "x" * 5000,
    ],
)
def test_no_page_title_can_end_or_change_the_link_it_is_the_text_of(title: str) -> None:
    address = "https://example.com/page?a=b&c=(d) e"
    cards: list[LinkCard | InviteCard] = [LinkCard(address, title, "link")]
    (block,) = link_blocks(cards, ENGLISH, 600)

    header, line = block.split("\n")  # (the title stays on one line)
    assert header == "`🔗` **› Link Shared!**"
    label, rest = line.removeprefix("[").split("](")
    assert rest == "https://example.com/page?a=b&c=%28d%29%20e)"  # (the address is the one of the link, and it ends there)
    assert not set("[]\\<>`*\n\u202e") & set(label)
    assert len(label) <= LINK_TITLE_MAX_CHARS


def test_a_title_that_grows_when_it_is_made_plain_is_cut_until_it_fits_the_room() -> None:
    assert _fit("||||||", 8) == "|\u200b|\u200b|\u200b|…"  # (every pair of them got a character between)
    assert _fit("short", 20) == "short"
    assert len(_fit("~" * 50, 30)) <= 30
    assert len(_fit("||||||", 1)) <= 3  # (there is hardly any room: what is left is the ellipsis)


def test_every_link_gets_its_share_of_the_field_and_an_address_too_long_for_a_title_leaves_it_plain() -> None:
    long_address = "https://example.com/" + "a" * 600
    cards = (
        LinkCard(long_address, "Title of a page with a very long address", "link"),
        LinkCard("https://example.com/b", "t" * 500, "link"),
        LinkCard("https://example.com/c", "u" * 500, "link"),
    )

    value = _field(cards=cards)

    first, second, third = value.split("\n\n")[:3]
    assert len(value) <= 1024
    assert first.split("\n")[1].startswith("Title of a page") and "](" not in first  # no room for the address: plain text
    assert second.split("\n")[1].startswith("[tttt") and third.split("\n")[1].startswith("[uuuu")


def test_the_thumbnail_of_a_video_is_the_banner_of_the_message_after_the_pictures_it_has_itself() -> None:
    thumbnail = "https://i.ytimg.com/vi/abc/maxresdefault.jpg"
    video = LinkCard("https://www.youtube.com/watch?v=abc", "A video", "youtube", thumbnail)
    other = LinkCard("https://example.com/p", "A page", "link")

    only = render_user_message(_message(cards=(video, other)), ENGLISH).embeds
    with_files = render_user_message(
        _message(cards=(video,), files=(OutgoingFile("media-1.png", b"x"),), media_urls=("https://cdn.example/a.gif",)),
        ENGLISH,
    ).embeds

    assert [embed.to_dict().get("image") for embed in only] == [{"url": thumbnail}]  # (the page has no picture)
    assert [embed.to_dict()["image"]["url"] for embed in with_files] == [
        "attachment://media-1.png",  # (what the user sent comes first)
        "https://cdn.example/a.gif",
        thumbnail,
    ]


@pytest.mark.parametrize(
    ("invite", "line"),
    [
        (
            InviteCard("https://discord.gg/xyz", "Cool Server", 50, 10),
            "[Cool Server](https://discord.gg/xyz) (`🟢10` - `👥50`)",
        ),
        (
            InviteCard("https://discord.gg/xyz", "Big", 1234567, 1500),
            "[Big](https://discord.gg/xyz) (`🟢1.500` - `👥1.234.567`)",
        ),
        (InviteCard("https://discord.gg/xyz", "No Online", 50), "[No Online](https://discord.gg/xyz) (`👥50`)"),
        (InviteCard("https://discord.gg/xyz", "Only Online", None, 7), "[Only Online](https://discord.gg/xyz) (`🟢7`)"),
        (InviteCard("https://discord.gg/xyz", "Bare Server"), "[Bare Server](https://discord.gg/xyz)"),
        (
            InviteCard("https://discord.gg/xyz", "*Fancy* | `Name` ~~x~~", 5, 1),
            "[∗Fancy∗ | 'Name' ~\u200b~x~\u200b~](https://discord.gg/xyz) (`🟢1` - `👥5`)",
        ),
    ],
)
def test_a_server_invite_is_told_like_a_link_with_the_name_as_the_link_and_the_numbers_beside_it(
    invite: InviteCard, line: str
) -> None:
    header, shown, blank, *rest = _value(GERMAN, cards=(invite,)).split("\n")
    assert (header, blank) == ("`📨` **› Server-Einladung geteilt!**", "")
    assert shown == line
    assert rest[0].startswith("[`🔩` Bot-Invite](")
    assert _value(ENGLISH, cards=(invite,)).startswith("`📨` **› Server Invite Shared!**\n")


def test_an_invite_is_one_block_among_the_others_and_no_embed_of_its_own() -> None:
    cards = (
        InviteCard("https://discord.gg/xyz", "Cool Server", 50, 10),
        LinkCard("https://example.com/p", "A page", "link"),
        LinkCard("https://example.com/q", "Another page", "github"),
        LinkCard("https://example.com/r", "A third page", "reddit"),
    )

    assert len(render_user_message(_message(cards=cards), ENGLISH).embeds) == 1  # (nothing below the message)
    blocks = _value(ENGLISH, cards=cards).split("\n\n")
    assert [block.split("\n")[0] for block in blocks[:-1]] == [
        "`🔗` **› Link Shared!**",
        "`💻` **› GitHub Link Shared!**",
        "`💬` **› Reddit Post Shared!**",  # (links first, and only so many blocks: the invite is the one left out)
    ]


def test_an_invite_that_comes_with_few_links_is_in_the_field_after_them() -> None:
    cards = (
        InviteCard("https://discord.gg/xyz", "Cool Server", 50, 10),
        LinkCard("https://example.com/p", "A page", "link"),
    )

    blocks = _value(ENGLISH, cards=cards).split("\n\n")

    assert [block.split("\n")[0] for block in blocks[:-1]] == ["`🔗` **› Link Shared!**", "`📨` **› Server Invite Shared!**"]


def test_a_text_that_is_too_long_is_cut_so_all_embeds_together_stay_within_discords_limit() -> None:
    cards = tuple(LinkCard(f"https://example.com/{n}", "t" * 300) for n in range(3))
    outgoing = render_user_message(_message(content="x" * 9000, reply=ReplyPreview("Bob", "y" * 120), cards=cards), ENGLISH)

    assert sum(len(embed) for embed in outgoing.embeds) <= 6000
    description = outgoing.embeds[0].description
    assert description is not None
    assert len(description) <= 4096
    assert description.endswith("x…\n\u2800")  # (the text is cut, the blank line above the field of the answer stays)

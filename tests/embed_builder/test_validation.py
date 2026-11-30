from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import Colour, Embed

from core.discord_api.limits import MAX_EMBED_COUNT, MAX_EMBED_GLOBAL_TEXT
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.embed.validation import (
    append_error,
    check_for_mention_perms,
    convert_to_datetime,
    convert_to_role_mentions,
    count_user_mentions,
    describe_role_mentions,
    embeds_text_length,
    format_timestamp_for_input,
    get_role_mention_count,
    has_room_for_error,
    is_everyone_mentioned,
    text_limit_problem,
    text_over_limit,
)
from tests.interactive.screen_support import LANGUAGE, make_interaction


def _role(role_id: int, name: str) -> SimpleNamespace:
    return SimpleNamespace(id=role_id, name=name, mention=f"<@&{role_id}>")


def _guild(*roles: SimpleNamespace, member_count: int | None = 1500) -> SimpleNamespace:
    return SimpleNamespace(
        roles=list(roles),
        get_role=lambda role_id: next((r for r in roles if r.id == role_id), None),
        member_count=member_count,
    )


# ------------------------------------------------------------------ mentions


def test_the_users_a_text_would_ping_are_counted_once_each() -> None:
    assert count_user_mentions("<@1> and <@!2> and <@1> again") == 2


def test_a_text_without_user_mentions_has_none_to_count() -> None:
    assert count_user_mentions("nobody here") is None


def test_a_role_typed_by_name_becomes_a_real_mention() -> None:
    guild = _guild(_role(5, "Mod"))

    assert convert_to_role_mentions("hello @mod!", guild) == "hello <@&5>!"  # type: ignore[arg-type]


def test_the_longer_role_name_is_replaced_first_so_a_shorter_one_cannot_steal_a_match() -> None:
    guild = _guild(_role(1, "Mod"), _role(2, "Moderator"))

    assert convert_to_role_mentions("@Moderator and @Mod", guild) == "<@&2> and <@&1>"  # type: ignore[arg-type]


def test_everyone_here_and_roles_without_a_name_are_not_turned_into_role_mentions() -> None:
    guild = _guild(_role(1, "@everyone"), _role(2, "@here"), _role(3, ""))

    text = "@everyone @here @"

    assert convert_to_role_mentions(text, guild) == text  # type: ignore[arg-type]


def test_a_text_without_an_at_sign_is_not_touched() -> None:
    assert convert_to_role_mentions("no roles", _guild(_role(1, "no"))) == "no roles"  # type: ignore[arg-type]


def test_everyone_and_here_and_roles_in_any_text_of_the_message_need_the_permission_to_mention() -> None:
    embed = Embed(title="t").add_field(name="n", value="<@&5>").set_footer(text="f").set_author(name="a")

    assert check_for_mention_perms("plain", [embed]) is True
    assert check_for_mention_perms("@everyone", []) is True
    assert check_for_mention_perms("plain", [Embed(title="t", description="d")]) is False


def test_everyone_and_here_are_told_apart_from_other_words() -> None:
    assert is_everyone_mentioned("hey @here") is True
    assert is_everyone_mentioned("hey everyone") is False


def test_how_many_people_a_mention_reaches_is_known_for_everyone_only() -> None:
    many = translate(LANGUAGE, "builder.embed.placeholders.many")
    guild = _guild()

    assert get_role_mention_count(LANGUAGE, "@everyone", guild) == "1,500"  # type: ignore[arg-type]
    assert get_role_mention_count(SupportedLanguage.GERMAN, "@everyone", guild) == "1.500"  # type: ignore[arg-type]
    assert get_role_mention_count(LANGUAGE, "@here", guild) == many  # type: ignore[arg-type]
    assert get_role_mention_count(LANGUAGE, "@everyone", None) == many
    assert get_role_mention_count(LANGUAGE, "@everyone", _guild(member_count=None)) == many  # type: ignore[arg-type]


def test_the_roles_a_text_would_ping_are_listed_once_in_the_order_they_appear() -> None:
    guild = _guild(_role(1, "A"), _role(2, "B"))

    roles = describe_role_mentions("<@&2> <@&1> <@&2> <@&99>", guild)  # type: ignore[arg-type]

    assert [role.id for role in roles] == [2, 1]  # 99 does not exist (any more)


# ------------------------------------------------------------------ timestamps


def test_a_unix_timestamp_in_seconds_or_milliseconds_is_taken_as_it_is() -> None:
    expected = datetime(2026, 1, 1, tzinfo=UTC)

    assert convert_to_datetime(str(int(expected.timestamp()))) == expected
    assert convert_to_datetime(str(int(expected.timestamp() * 1000))) == expected


def test_a_date_is_read_as_german_time_and_stored_as_utc() -> None:
    assert convert_to_datetime("2026-08-14 20:00") == datetime(2026, 8, 14, 18, 0, tzinfo=UTC)
    assert convert_to_datetime("14.08.2026 20:00") == datetime(2026, 8, 14, 18, 0, tzinfo=UTC)


def test_nothing_or_nonsense_is_no_timestamp() -> None:
    for text in ("", "   ", "no date at all, really"):
        with pytest.raises(ValueError):
            convert_to_datetime(text)


def test_a_stored_timestamp_is_shown_in_german_time_again() -> None:
    assert format_timestamp_for_input(datetime(2026, 8, 14, 18, 0, tzinfo=UTC)) == "2026-08-14 20:00"


# ------------------------------------------------------------------ the limits of a message


def _embed_of(length: int) -> Embed:
    return Embed(description="x" * length)


def test_the_text_of_all_embeds_is_added_up() -> None:
    assert embeds_text_length([_embed_of(10), _embed_of(5)]) == 15
    assert embeds_text_length([]) == 0


def test_text_over_the_limit_is_what_exceeds_it_after_the_change() -> None:
    embeds = [_embed_of(MAX_EMBED_GLOBAL_TEXT - 100)]

    assert text_over_limit(embeds) == 0
    assert text_over_limit(embeds, added=150) == 50
    assert text_over_limit(embeds, removed=500, added=550) == 0
    assert text_over_limit([_embed_of(MAX_EMBED_GLOBAL_TEXT + 7)]) == 7


def test_the_problem_names_the_limit_and_the_excess() -> None:
    text = text_limit_problem(LANGUAGE, 1234)

    assert "6,000" in text and "1,234" in text


def test_an_error_needs_room_for_one_more_embed_and_its_text() -> None:
    assert has_room_for_error([_embed_of(10)], "oops") is True
    assert has_room_for_error([_embed_of(1)] * MAX_EMBED_COUNT, "oops") is False
    assert has_room_for_error([_embed_of(MAX_EMBED_GLOBAL_TEXT - 3)], "oops") is False
    assert has_room_for_error([_embed_of(MAX_EMBED_GLOBAL_TEXT - 4)], "oops") is True


async def test_an_error_is_added_to_the_screen_as_a_red_embed() -> None:
    interaction, view = make_interaction(), MagicMock()
    base = [Embed(title="Screen")]

    await append_error(interaction, base, view, "Oops")

    sent = interaction.response.edit_message.await_args_list[-1].kwargs
    assert sent["view"] is view and sent["embeds"][:1] == base
    assert sent["embeds"][1].description == "Oops" and sent["embeds"][1].colour == Colour.red()
    assert len(base) == 1  # the screen's own embeds stay as they were


async def test_an_error_that_does_not_fit_is_sent_as_a_private_message() -> None:
    interaction = make_interaction()
    interaction.response.send_message = AsyncMock()

    await append_error(interaction, [_embed_of(MAX_EMBED_GLOBAL_TEXT)], MagicMock(), "Oops")

    interaction.response.send_message.assert_awaited_once_with("Oops", ephemeral=True)
    interaction.response.edit_message.assert_not_awaited()

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from discord.utils import format_dt

from core.enums.language import SupportedLanguage
from features.misc.builder.interactive.editor.action_screens import (
    message_lines,
    message_preview,
    message_sections,
    variables_help,
)
from features.misc.builder.interactive.editor.describe import Section, section_field, section_fields, sections_text
from features.misc.builder.interactive.messages import t
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload, PayloadKind
from features.misc.builder.interactive.outgoing.variables import FORM_VARIABLES, NO_ANSWER, VARIABLES, render_variables
from tests.interactive.fakes import sample_author, sample_channel
from tests.shared_support import dicts

LANGUAGE = SupportedLanguage.ENGLISH
LOCALES = Path(__file__).resolve().parents[3] / "locales"
NOW = datetime(2026, 11, 12, 10, 30, tzinfo=UTC)


def _render(text: str, *, channel: Any = None, member: Any = None, **keywords: Any) -> str:
    channel = channel or sample_channel()
    member = member or sample_author()
    return render_variables(
        text,
        member=member,
        guild=channel.guild,
        channel=channel,
        now=NOW,
        **keywords,
    )


# ------------------------------------------------------------------ what the variables are replaced by


def test_the_variables_about_the_person_are_replaced() -> None:
    rendered = _render("{user}|{user.name}|{user.username}|{user.id}")

    assert rendered == "<@5>|Yannic|yannic|5"


def test_the_dates_are_timestamps_that_every_reader_sees_in_their_own_time_zone() -> None:
    author = sample_author()

    assert _render("{user.created}") == format_dt(author.created_at, "D")
    assert _render("{user.joined}") == format_dt(author.joined_at, "D")
    assert _render("{date} {time}") == f"{format_dt(NOW, 'D')} {format_dt(NOW, 't')}"
    assert _render("{date}").startswith("<t:") and _render("{date}").endswith(":D>")


def test_a_join_date_that_is_not_known_is_a_dash() -> None:
    author = sample_author()
    author.joined_at = None

    assert _render("{user.joined}", member=author) == NO_ANSWER


def test_the_server_and_the_channel_are_replaced() -> None:
    assert _render("{server}|{server.members}|{channel}") == "Clank HQ|42|<#7>"


def test_the_member_count_falls_back_to_the_members_that_are_known() -> None:
    channel = sample_channel()
    channel.guild.member_count = None
    channel.guild.members = [object(), object(), object()]

    assert _render("{server.members}", channel=channel) == "3"


def test_the_answers_are_replaced_one_by_one_or_all_at_once() -> None:
    answers = [("Name?", "Yannic"), ("Why?", "")]

    assert _render("{answer.1}|{answer.2}|{answer.3}", answers=answers) == f"Yannic|{NO_ANSWER}|{NO_ANSWER}"
    assert _render("{answers}", answers=answers) == f"**Name?**\nYannic\n\n**Why?**\n{NO_ANSWER}"
    assert _render("{answers}") == NO_ANSWER


def test_what_is_not_a_variable_stays_as_it_was_typed() -> None:
    assert _render("{users} {user.nick} {Server} {} {{user}} {date.x}") == "{users} {user.nick} {Server} {} {<@5>} {date.x}"


@pytest.mark.parametrize("name", [*VARIABLES, *FORM_VARIABLES])
def test_every_listed_variable_is_really_replaced(name: str) -> None:
    assert _render(f"{{{name}}}", answers=[("Name?", "Yannic")]) != f"{{{name}}}"


# ------------------------------------------------------------------ what the editor lists


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_variable_is_explained_in_every_language(language: SupportedLanguage) -> None:
    data = json.loads((LOCALES / language.value / "builder" / "interactive.json").read_text(encoding="utf8"))
    explained = data["action_screen"]["variables"]

    for name in (*VARIABLES, *FORM_VARIABLES):
        key = "answer" if name.startswith("answer.") else name.replace(".", "_")
        assert explained[key].strip(), name
    assert explained["title"].strip()


def test_the_list_has_a_heading_and_one_quoted_line_per_variable() -> None:
    lines = variables_help(LANGUAGE, in_form=False).split("\n")

    assert lines[0] == "**Supported variables:**"
    assert lines[1] == "> `{user}` - mentions the person"
    assert [line.split("`")[1] for line in lines[1:]] == [f"{{{name}}}" for name in VARIABLES]
    assert all(line.startswith("> `{") and " - " in line for line in lines[1:])


def test_the_answers_are_only_listed_for_what_a_form_does() -> None:
    plain = variables_help(LANGUAGE, in_form=False)
    form = variables_help(LANGUAGE, in_form=True)

    assert "{answers}" not in plain and "{answer.1}" not in plain
    assert "> `{answers}` - " in form and "> `{answer.1}` - " in form
    assert form.startswith(plain)  # everything else stays the same


def test_the_list_is_short_enough_for_an_info_text() -> None:
    for language in SupportedLanguage:
        assert len(variables_help(language, in_form=True)) < 1500


# ------------------------------------------------------------------ test data


def test_the_person_who_sets_it_up_and_the_channel_of_the_editor_stand_in() -> None:
    preview = message_preview(LANGUAGE, sample_author(), sample_channel())

    assert preview("Hi {user.name} ({user}) on {server} in {channel}") == "Hi Yannic (<@5>) on Clank HQ in <#7>"
    assert preview("{user.username} {user.id} {server.members}") == "yannic 5 42"


def test_every_question_of_a_form_has_a_sample_answer() -> None:
    preview = message_preview(LANGUAGE, sample_author(), sample_channel(), ["Name?", "Why?"])

    assert preview("{answer.1} / {answer.2} / {answer.3}") == f"Sample answer 1 / Sample answer 2 / {NO_ANSWER}"
    assert preview("{answers}") == "**Name?**\nSample answer 1\n\n**Why?**\nSample answer 2"


# ------------------------------------------------------------------ the message as it is shown


def test_the_text_is_shown_as_it_was_written_with_the_variables_filled() -> None:
    preview = message_preview(LANGUAGE, sample_author(), sample_channel())
    payload = MessagePayload("# Welcome {user.name}\n**bold** and *italic* on {server}")

    assert message_lines(LANGUAGE, payload, preview) == ["# Welcome Yannic", "**bold** and *italic* on Clank HQ"]
    assert message_lines(LANGUAGE, payload) == ["# Welcome {user.name}", "**bold** and *italic* on {server}"]


def test_no_quotation_marks_and_no_cut_after_a_few_words() -> None:
    text = "word " * 30  # 150 characters, more than the short description in the lists keeps

    assert message_lines(LANGUAGE, MessagePayload(text)) == [text.strip()]


def test_a_template_is_named_and_the_text_it_comes_with_is_not_shown() -> None:
    embed = MessagePayload("text of the template", PayloadKind.EMBED, "Welcome", dicts({"title": "x"}))
    container = MessagePayload("", PayloadKind.CONTAINER, "Rules", dicts({"kind": "text_display", "content": "x"}))
    preview = message_preview(LANGUAGE, sample_author(), sample_channel())

    for shown_with in (None, preview):
        assert message_lines(LANGUAGE, embed, shown_with) == ["Embed template `Welcome`"]
        assert message_lines(LANGUAGE, container, shown_with) == ["Container template `Rules`"]


def test_the_embed_builder_shows_a_template_like_the_container_builder_does() -> None:
    embed = Action(
        ActionType.REPLY, payload=MessagePayload("text of the template", PayloadKind.EMBED, "Welcome", dicts({"t": 1}))
    )

    (message,) = [section for section in message_sections(LANGUAGE, embed) if section.lines[0].startswith("Embed")]

    assert message.lines[0] == "Embed template `Welcome`"
    assert message.name == t(
        LANGUAGE, "action_screen.section.template"
    )  # it is no "message content" - it is the whole message


def test_a_template_and_a_text_of_ones_own_are_alternatives_and_the_summary_says_which_it_is() -> None:
    template = Action(ActionType.REPLY, payload=MessagePayload("", PayloadKind.EMBED, "Welcome", dicts({"t": 1})))
    text = Action(ActionType.REPLY, payload=MessagePayload("Hello"))
    nothing = Action(ActionType.REPLY, payload=None)

    def titles(action: Action) -> list[str]:
        return [section.name for section in message_sections(LANGUAGE, action)]

    message, own = t(LANGUAGE, "action_screen.section.message"), t(LANGUAGE, "action_screen.section.template")
    assert message not in titles(template) and own in titles(template)  # the template stands where the text would be
    assert own not in titles(text) and message in titles(text)
    assert own not in titles(nothing) and message in titles(nothing)  # without a message it is still "message content"


def test_the_summary_of_a_template_says_how_to_take_a_text_of_ones_own_instead() -> None:
    template = Action(
        ActionType.REPLY, payload=MessagePayload("", PayloadKind.CONTAINER, "Rules", dicts({"kind": "text_display"}))
    )
    text = Action(ActionType.REPLY, payload=MessagePayload("Hello"))

    (shown,) = [s for s in message_sections(LANGUAGE, template) if s.name == t(LANGUAGE, "action_screen.section.template")]
    (own,) = [s for s in message_sections(LANGUAGE, text) if s.name == t(LANGUAGE, "action_screen.section.message")]

    hint = t(LANGUAGE, "action_screen.message.template_hint")
    assert shown.lines[-1] == hint and t(LANGUAGE, "action_screen.message.edit") in hint  # it names the button
    assert hint not in own.lines  # a text of one's own needs no such note


def test_an_empty_message_says_so() -> None:
    assert message_lines(LANGUAGE, None) == message_lines(LANGUAGE, MessagePayload(""))
    assert len(message_lines(LANGUAGE, None)) == 1


def test_a_message_that_is_too_long_for_a_part_of_the_summary_is_cut_with_a_note() -> None:
    many_lines = "\n".join(f"{number}. " + "x" * 90 for number in range(1, 40))

    lines = message_lines(LANGUAGE, MessagePayload(many_lines))

    assert sum(len(line) + 3 for line in lines) <= 1000
    assert lines[-1].startswith("…") and lines[0] == "1. " + "x" * 90
    single = message_lines(LANGUAGE, MessagePayload("y" * 2000))
    assert len(single) == 1 and single[0].endswith("…") and len(single[0]) + 3 <= 1000


def test_the_message_part_is_not_quoted() -> None:
    sections = message_sections(LANGUAGE, Action(ActionType.REPLY, payload=MessagePayload("**hi**\nthere")), preview=None)
    message = sections[1]

    assert message.quoted is False and sections[0].quoted is True
    assert section_field(message)[1] == "**hi**\nthere"
    assert section_field(sections[0])[1].startswith("> ")


def test_an_embed_shows_unquoted_text_without_a_quote_mark_on_its_lines() -> None:
    fields = section_fields([Section("💬", "Message", ["# Title", "text"], quoted=False)])

    assert fields == [("`💬` - Message", "# Title\ntext", False)]


def test_a_container_puts_unquoted_text_below_its_name_even_when_it_is_one_line() -> None:
    quoted = Section("💬", "Message", ["hi"])
    unquoted = Section("💬", "Message", ["# hi"], quoted=False)
    several = Section("💬", "Message", ["a", "b"], quoted=False)

    assert sections_text([quoted]) == ["`💬` ~ **Message:** hi"]
    assert sections_text([unquoted]) == ["`💬` ~ **Message:**", "# hi"]  # a heading only works at the start of a line
    assert sections_text([several]) == ["`💬` ~ **Message:**", "a", "b"]


def test_dates_and_member_counts_do_not_need_the_member_to_be_a_real_one() -> None:
    member: Any = SimpleNamespace(mention="<@5>", display_name="A", name="a", id=5, created_at=NOW, joined_at=NOW)
    guild: Any = SimpleNamespace(name="G", member_count=2, members=[])

    text = render_variables(
        "{user.name} {server.members}",
        member=member,
        guild=guild,
        channel=None,
    )

    assert text == "A 2"

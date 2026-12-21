from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from discord import Embed
from discord.ui import Button, Container, LayoutView, TextDisplay

from core.db.models.global_chat.rules import GlobalChatRules
from core.db.repositories.global_chat import rules_repository
from core.db.repositories.global_chat.rules_repository import RulesRecord
from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common import team as team_module
from features.global_chat.common.team import is_global_team
from features.global_chat.config import (
    RULES_EMBED_MAX_COUNT,
    RULES_TEMPLATE_MAX_COMPONENTS,
    RULES_TEMPLATE_MAX_TEXT,
    RULES_VERSION,
)
from features.global_chat.rules.rules import (
    RulesBook,
    RulesProblem,
    check_embeds,
    check_rules,
    check_template,
    has_buttons,
    rebuilt_embeds,
)
from features.global_chat.rules.verification import VerificationService, VerificationView
from tests.db_support import FakeSession, compiled, sql, use_session
from tests.global_chat.rules.rules_support import team_member
from tests.global_chat.runtime_support import NOW, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH
pytestmark = pytest.mark.usefixtures("home_server")

RULES_DATA: list[dict[str, object]] = [
    {
        "kind": "container",
        "accent_colour": 5793266,
        "spoiler": False,
        "children": [
            {"kind": "text_display", "content": "### House rules"},
            {"kind": "separator", "visible": True, "spacing": 1},
            {"kind": "text_display", "content": "1. Be kind"},
        ],
    }
]

EMBED_DATA: list[dict[str, object]] = [
    {"title": "House rules", "description": "1. Be kind", "color": 5793266, "type": "rich"},
]


def _colour_value(embed: Embed) -> int | None:
    colour = embed.colour
    return colour.value if colour is not None else None


def _texts(view: LayoutView) -> list[str]:
    return [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]


def _texts_of(items: list[Any]) -> list[str]:
    view = LayoutView()
    for item in items:
        view.add_item(item)
    return _texts(view)


#
#                                       WHO IS THE GLOBAL-TEAM
#


def test_the_team_is_the_administrators_of_the_home_server_for_now() -> None:
    assert is_global_team(team_member()) is True
    assert is_global_team(team_member(administrator=False)) is False  # a member of the home server without administrator
    assert is_global_team(team_member(guild_id=1)) is False  # an administrator of any other server


# noinspection PyUnresolvedReferences
def test_nobody_is_in_the_team_when_there_is_no_home_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(team_module, "HOME_GUILD_ID", "0")

    assert is_global_team(team_member(guild_id=1)) is False


#
#                                       STORING THE RULES
#


async def test_the_replaced_rules_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    row = GlobalChatRules(
        language=GERMAN, kind=RulesKind.EMBED, content="Hello", components=EMBED_DATA, set_by=5, updated_at=NOW
    )
    session = use_session(monkeypatch, rules_repository, FakeSession(scalars_result=[row]))

    assert await rules_repository.list_rules() == [RulesRecord(GERMAN, RulesKind.EMBED, "Hello", EMBED_DATA, 5, NOW)]
    assert "ORDER BY global_chat_rules.language" in sql(session.statements[0])


async def test_the_rules_of_a_language_are_stored_or_replaced_in_one_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    session = use_session(monkeypatch, rules_repository, FakeSession())

    await rules_repository.save_rules(RulesRecord(ENGLISH, RulesKind.CONTAINER, "", RULES_DATA, 5, NOW))

    statement = sql(session.statements[0])
    assert statement.startswith("INSERT INTO global_chat_rules")
    assert "ON DUPLICATE KEY UPDATE" in statement
    assert compiled(session.statements[0]).params["set_by"] == 5
    assert session.commits == 1


@pytest.mark.parametrize("rowcount", [0, 1])
async def test_deleting_the_rules_of_a_language_says_whether_they_were_replaced(
    monkeypatch: pytest.MonkeyPatch, rowcount: int
) -> None:
    session = use_session(monkeypatch, rules_repository, FakeSession(rowcount=rowcount))

    assert await rules_repository.delete_rules(ENGLISH) is bool(rowcount)

    assert sql(session.statements[0]).startswith("DELETE FROM global_chat_rules")


#
#                                       CHECKING THE RULES
#


@pytest.mark.parametrize(
    ("data", "has"),
    [
        ([{"kind": "action_row", "items": []}], True),
        (
            [{"kind": "container", "children": [{"kind": "text_display", "content": "x", "button": {"kind": "button"}}]}],
            True,
        ),
        ([{"kind": "select"}], True),
        (RULES_DATA, False),
        ([], False),
        ("text", False),
    ],
)
def test_buttons_and_dropdowns_are_found_wherever_they_are(data: object, has: bool) -> None:
    assert has_buttons(data) is has


def test_rules_that_can_be_shown_have_no_problem() -> None:
    assert check_template(RULES_DATA) is None


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        ([], RulesProblem.EMPTY),
        ([{"kind": "container", "children": []}], RulesProblem.EMPTY),  # nothing is left of it
        ([{"kind": "container", "children": [{"kind": "action_row", "items": []}]}], RulesProblem.INTERACTIVE),
        (
            [
                {
                    "kind": "container",
                    "children": [{"kind": "text_display", "content": "x" * (RULES_TEMPLATE_MAX_TEXT // 2 + 1)}] * 2,
                }
            ],
            RulesProblem.TOO_LONG,
        ),
        (
            [{"kind": "container", "children": [{"kind": "text_display", "content": "x"}] * RULES_TEMPLATE_MAX_COMPONENTS}],
            RulesProblem.TOO_MANY,
        ),
    ],
)
def test_what_cannot_be_the_rules_is_told_why(data: list[dict[str, object]], problem: RulesProblem) -> None:
    assert check_template(data) is problem


#
#                                       EMBEDS AS THE RULES
#


def test_stored_embeds_are_rebuilt_as_far_as_they_can_be() -> None:
    broken: dict[str, object] = {"author": "not a dict", "title": "x"}

    embeds = rebuilt_embeds([broken, *EMBED_DATA])

    assert [embed.title for embed in embeds] == ["House rules"]
    assert embeds[0] is not rebuilt_embeds(EMBED_DATA)[0]  # (made anew every time)


def test_a_message_of_embeds_that_fits_the_prompt_has_no_problem() -> None:
    assert check_embeds("", EMBED_DATA) is None
    assert check_embeds("Read this", []) is None  # a text alone is something, too
    assert check_rules(RulesKind.EMBED, "", EMBED_DATA) is None
    assert check_rules(RulesKind.CONTAINER, "", RULES_DATA) is None


@pytest.mark.parametrize(
    ("content", "data", "problem"),
    [
        ("", [], RulesProblem.EMPTY),
        ("  ", [{"author": "not a dict"}], RulesProblem.EMPTY),  # nothing is left of it
        ("", [{"title": "x"}] * (RULES_EMBED_MAX_COUNT + 1), RulesProblem.TOO_MANY_EMBEDS),
        ("", [{"description": "x" * (RULES_TEMPLATE_MAX_TEXT + 1)}], RulesProblem.TOO_LONG),
        ("x" * 1500, [{"description": "y" * 1200}], RulesProblem.TOO_LONG),  # the text of the message counts as well
    ],
)
def test_what_cannot_be_the_rules_as_embeds_is_told_why(
    content: str, data: list[dict[str, object]], problem: RulesProblem
) -> None:
    assert check_embeds(content, data) is problem
    assert check_rules(RulesKind.EMBED, content, data) is problem


#
#                                       THE RULES BOOK
#


async def _replace(
    book: RulesBook, language: SupportedLanguage, *, kind: RulesKind = RulesKind.CONTAINER, **fields: Any
) -> None:
    arguments: dict[str, Any] = {
        "kind": kind,
        "content": "",
        "components": RULES_DATA if kind is RulesKind.CONTAINER else EMBED_DATA,
        "set_by": 5,
        "require_reacceptance": False,
    }
    await book.replace(language, **{**arguments, **fields})


@pytest.mark.usefixtures("stored")
async def test_the_built_in_rules_are_shown_until_they_are_replaced() -> None:
    book = RulesBook()
    await book.load()

    items = book.items(GERMAN)

    assert len(items) == 1
    assert isinstance(items[0], Container)
    assert book.replaced(GERMAN) is None
    assert book.version == RULES_VERSION


async def test_what_the_database_knows_is_loaded(stored: SimpleNamespace) -> None:
    record = RulesRecord(GERMAN, RulesKind.CONTAINER, "", RULES_DATA, 5, NOW)
    stored.list_rules.return_value = [record]
    stored.get_counter.return_value = 2
    book = RulesBook()

    await book.load()

    assert book.replaced(GERMAN) == record
    assert book.replaced(ENGLISH) is None
    assert book.version == RULES_VERSION + 2


async def test_a_replaced_language_shows_the_new_rules_and_the_other_keeps_its_text(stored: SimpleNamespace) -> None:
    book = RulesBook()
    await _replace(book, GERMAN)

    assert "### House rules" in _texts_of(book.items(GERMAN))
    assert any(translate(ENGLISH, "global_chat.rules.title") in line for line in _texts_of(book.items(ENGLISH)))
    saved: RulesRecord = stored.save_rules.await_args.args[0]
    assert (saved.language, saved.kind, saved.set_by) == (GERMAN, RulesKind.CONTAINER, 5)
    stored.add_to_counter.assert_not_awaited()
    assert book.version == RULES_VERSION


async def test_rules_made_with_embeds_are_shown_as_embeds_and_not_as_components(stored: SimpleNamespace) -> None:
    book = RulesBook()
    await _replace(book, ENGLISH, kind=RulesKind.EMBED, content="Read this")

    shown = book.embeds(ENGLISH)

    assert shown is not None
    assert shown.content == "Read this"
    assert [(embed.title, embed.description, _colour_value(embed)) for embed in shown.embeds] == [
        ("House rules", "1. Be kind", 5793266)
    ]
    assert book.embeds(GERMAN) is None  # the other language has the built-in text
    assert any(translate(ENGLISH, "global_chat.rules.title") in line for line in _texts_of(book.items(ENGLISH)))
    saved: RulesRecord = stored.save_rules.await_args.args[0]
    assert (saved.kind, saved.content, saved.components) == (RulesKind.EMBED, "Read this", EMBED_DATA)


@pytest.mark.usefixtures("stored")
async def test_rules_made_with_a_container_are_no_embeds() -> None:
    book = RulesBook()
    await _replace(book, ENGLISH)

    assert book.embeds(ENGLISH) is None
    assert "### House rules" in _texts_of(book.items(ENGLISH))


@pytest.mark.usefixtures("stored")
async def test_embed_rules_without_anything_that_can_be_rebuilt_fall_back_to_the_built_in_rules() -> None:
    book = RulesBook()
    await _replace(book, ENGLISH, kind=RulesKind.EMBED, components=[{"author": "not a dict"}])
    assert book.embeds(ENGLISH) is None

    await _replace(book, ENGLISH, kind=RulesKind.EMBED, components=[{"author": "not a dict"}], content="Just a text")
    shown = book.embeds(ENGLISH)
    assert shown is not None and (shown.content, shown.embeds) == ("Just a text", [])


@pytest.mark.usefixtures("stored")
async def test_rules_that_cannot_be_rebuilt_any_more_fall_back_to_the_built_in_rules() -> None:
    book = RulesBook()
    await _replace(book, ENGLISH, components=[{"kind": "bogus"}])

    assert any(translate(ENGLISH, "global_chat.rules.title") in line for line in _texts_of(book.items(ENGLISH)))


async def test_everybody_has_to_accept_again_only_when_the_team_asks_for_it(stored: SimpleNamespace) -> None:
    book = RulesBook()

    await _replace(book, ENGLISH, require_reacceptance=True)

    stored.add_to_counter.assert_awaited_once_with("rules_revision", 1)
    assert book.version == RULES_VERSION + 1

    assert await book.reset(ENGLISH, require_reacceptance=True) is True
    assert book.version == RULES_VERSION + 2
    assert book.replaced(ENGLISH) is None


async def test_resetting_rules_that_were_not_replaced_changes_nothing(stored: SimpleNamespace) -> None:
    stored.delete_rules.return_value = False
    book = RulesBook()

    assert await book.reset(GERMAN, require_reacceptance=True) is False

    stored.add_to_counter.assert_not_awaited()
    assert book.version == RULES_VERSION


@pytest.mark.usefixtures("stored")
async def test_resetting_without_a_new_acceptance_keeps_the_version() -> None:
    book = RulesBook()
    await _replace(book, GERMAN)

    assert await book.reset(GERMAN, require_reacceptance=False) is True

    assert book.version == RULES_VERSION


#
#                                       THE PROMPT FOR A NEW USER
#


class FakeService:
    def __init__(self, book: RulesBook) -> None:
        self.rules = book


@pytest.mark.usefixtures("stored")
async def test_a_user_who_accepted_older_rules_is_asked_again_after_a_new_acceptance_was_asked_for() -> None:
    runtime = make_runtime()
    service = VerificationService(AsyncMock(), runtime.rules)
    service.verified[7] = RULES_VERSION
    assert service.is_verified(7)

    await _replace(runtime.rules, ENGLISH, require_reacceptance=True)

    assert not service.is_verified(7)


@pytest.mark.usefixtures("stored")
async def test_a_prompt_does_not_show_the_rules_whether_they_were_replaced_or_not() -> None:
    book = RulesBook()
    await _replace(book, GERMAN)

    replaced = VerificationView(FakeService(book), 5, GERMAN)  # type: ignore[arg-type]
    built_in = VerificationView(FakeService(book), 5, ENGLISH)  # type: ignore[arg-type]

    for view in (replaced, built_in):
        assert [type(child).__name__ for child in view.children] == ["Container"]  # (the rules are read with a command)
        assert not any("House rules" in text for text in _texts(view))
        assert not any(translate(GERMAN, "global_chat.rules.title") in text for text in _texts(view))
        assert any(isinstance(child, Button) for child in view.walk_children())  # the button to accept is there

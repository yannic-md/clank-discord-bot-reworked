import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import ActionRow, Button, Label, Select, TextDisplay, TextInput

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.describe import BLANK_LINE, BULLET, BULLET_ACTIVE
from features.misc.builder.interactive.editor.modals import FormLookModal, QuestionModal
from features.misc.builder.interactive.models import MAX_QUESTIONS_PER_FORM, Question
from tests.interactive.screen_support import AnyView, find_button, input_label

LANGUAGE = SupportedLanguage.ENGLISH
DE = SupportedLanguage.GERMAN
LOCALES = Path(__file__).resolve().parents[3] / "locales"


@pytest.fixture(params=["embed", "container"])
def builder(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    if request.param == "embed":
        session = BuilderSession(
            guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
        )
        return session, embed_views
    session = ContainerBuilderSession(  # type: ignore[assignment]
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    return session, container_views


def _form(session, questions: int = 0) -> ItemDraft:  # type: ignore[no-untyped-def]
    return session.library.new_draft(
        DraftKind.FORM, label="Apply", questions=[Question(f"Question {number}") for number in range(1, questions + 1)]
    )


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _text(view: AnyView) -> str:
    if hasattr(view, "info_embed"):
        embed = view.info_embed
        return f"{embed.title}\n{embed.description}"
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def _rows(view: AnyView) -> list[list[str]]:
    """The labels of the buttons, row by row (the rows of an embed screen by their number)."""
    if isinstance(view.children[0], ActionRow) or any(isinstance(child, ActionRow) for child in view.children):
        return [
            [child.label or "" for child in row.children if isinstance(child, Button)]
            for row in view.children
            if isinstance(row, ActionRow)
        ]
    by_row: dict[int, list[str]] = {}
    for child in view.children:
        if isinstance(child, Button):
            by_row.setdefault(child.row or 0, []).append(child.label or "")
    return [by_row[row] for row in sorted(by_row)]


def _button(view: AnyView, label: str) -> Button:
    return find_button(view, label)


# ------------------------------------------------------------------ "Edit form"


def test_the_title_and_the_questions_sit_in_the_first_row_next_to_back(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    form = _form(session, 2)

    rows = _rows(views.FormView(session, form.id))

    assert rows == [["Back", "Title", "Questions"], ["Actions", "Restrictions"]]


def test_the_german_form_screen_has_the_same_rows(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    session.language = DE
    form = _form(session)

    assert _rows(views.FormView(session, form.id)) == [["Zurück", "Titel", "Fragen"], ["Aktionen", "Bedingungen"]]


async def test_the_buttons_in_the_first_row_still_do_what_they_did(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    form = _form(session, 1)
    view = views.FormView(session, form.id)

    title = _interaction()
    await _button(view, "Title").callback(title)
    assert isinstance(title.response.send_modal.await_args_list[-1].args[0], FormLookModal)

    questions = _interaction()
    await _button(view, "Questions").callback(questions)
    assert isinstance(questions.response.edit_message.await_args_list[-1].kwargs["view"], views.QuestionsView)


def test_a_blank_line_follows_the_info_text_of_the_embed_screen() -> None:
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    form = _form(session, 1)

    embed = embed_views.FormView(session, form.id).info_embed

    assert (embed.description or "").endswith(f"\n{BLANK_LINE}")


def test_the_fields_of_the_embed_screen_have_who_first_the_questions_last_and_a_blank_line_between() -> None:
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    form = _form(session, 2)

    fields = embed_views.FormView(session, form.id).info_embed.fields

    assert [field.name for field in fields] == ["`🔐` - Who can use it", "`⚙️` - When submitted", "`❓` - Questions (2)"]
    assert [field.inline for field in fields] == [False, False, False]  # each one has a row to itself
    assert [(field.value or "").endswith(BLANK_LINE) for field in fields] == [True, True, False]
    assert (fields[2].value or "").startswith("> 1. Question 1\n> 2. Question 2")


def test_the_container_screen_lists_the_parts_in_the_same_order() -> None:
    session = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    form = _form(session, 1)

    text = _text(container_views.FormView(session, form.id))

    assert text.index("Who can use it") < text.index("When submitted") < text.index("Questions (1)")


# ------------------------------------------------------------------ "Questions of ..."


def test_the_questions_screen_names_neither_a_maximum_nor_that_there_are_no_questions(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    for language in SupportedLanguage:
        session.language = language
        form = _form(session)

        lines = [line for line in _text(views.QuestionsView(session, form.id)).split("\n") if line.strip()]

        assert len(lines) == 2  # the title and what the screen is for
        assert str(MAX_QUESTIONS_PER_FORM) not in lines[1] and "{" not in lines[1]
        assert "builder." not in "\n".join(lines)


@pytest.mark.parametrize(("language", "label"), [(LANGUAGE, "Add question"), (DE, "Frage hinzufügen")])
def test_the_button_says_add_a_question(builder, language: SupportedLanguage, label: str) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    session.language = language
    form = _form(session)

    assert label in _rows(views.QuestionsView(session, form.id))[0]


@pytest.mark.parametrize(("language", "heading"), [(LANGUAGE, "**Added questions:**"), (DE, "**Hinzugefügte Fragen:**")])
def test_the_added_questions_are_listed_under_a_bold_heading_after_a_blank_line(  # type: ignore[no-untyped-def]
    builder, language: SupportedLanguage, heading: str
) -> None:
    session, views = builder
    session.language = language
    form = _form(session, 2)

    lines = _text(views.QuestionsView(session, form.id)).split("\n")

    position = lines.index(heading)
    assert lines[position - 1] == ""  # the line break that sets the list apart from the description

    def listed(line: str) -> str:
        return line.removeprefix(BULLET_ACTIVE).removeprefix(BULLET).strip()

    assert [listed(line) for line in lines[position + 1 :]] == ["1. Question 1", "2. Question 2"]


def test_there_is_no_heading_without_questions(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    form = _form(session)

    assert "Added questions" not in _text(views.QuestionsView(session, form.id))


def test_the_dropdown_still_lists_the_questions(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    form = _form(session, 2)

    view = views.QuestionsView(session, form.id)

    (switch,) = [child for child in view.walk_children() if isinstance(child, Select)]
    assert [option.label for option in switch.options] == ["1. Question 1", "2. Question 2"]


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_texts_of_the_questions_screen_in_the_locale_files(language: SupportedLanguage) -> None:
    # both builders show the same text: it lives in the shared locale of the button and dropdown screens
    data = json.loads((LOCALES / language.value / "builder" / "interactive.json").read_text(encoding="utf8"))
    questions = data["screens"]["questions"]

    assert "{max}" not in questions["description"]
    assert "empty" not in questions and questions["list"].strip()


# ------------------------------------------------------------------ the modal in which a question is written


def _modal(language: SupportedLanguage = LANGUAGE) -> QuestionModal:
    draft = ItemDraft(id=1, kind=DraftKind.FORM)
    return QuestionModal(language, draft, None, AsyncMock())


def test_the_length_is_asked_right_below_the_hint() -> None:
    modal = _modal()

    kinds = [("input", child) if isinstance(child, TextInput) else ("label", child) for child in modal.children]
    assert [kind for kind, _child in kinds] == ["input", "input", "input", "label", "label"]
    label, hint, length = (child for kind, child in kinds[:3])
    assert label is modal.label_input
    assert hint is modal.hint_input and length is modal.length_input
    assert [child.component for child in modal.children[3:] if isinstance(child, Label)] == [
        modal.format_input,
        modal.required_input,
    ]


@pytest.mark.parametrize(
    ("language", "length", "hint"),
    [
        (LANGUAGE, "How many characters are allowed?", "What hint belongs in the field?"),
        (DE, "Wie viele Zeichen sind erlaubt?", "Welcher Hinweis soll im Feld stehen?"),
    ],
)
def test_the_length_question_is_worded_as_what_is_allowed(language: SupportedLanguage, length: str, hint: str) -> None:
    modal = _modal(language)

    assert length in (input_label(modal.length_input) or "")
    assert hint in (input_label(modal.hint_input) or "")
    labels = [input_label(child) for child in modal.children if isinstance(child, TextInput)]
    assert labels.index(input_label(modal.length_input)) == labels.index(input_label(modal.hint_input)) + 1


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_modal_fits_discords_limits_in_its_new_order(language: SupportedLanguage) -> None:
    modal = _modal(language)

    assert len(modal.to_components()) == 5
    for child in modal.children:
        if isinstance(child, Label):
            assert 0 < len(child.text) <= 45
        else:
            assert 0 < len(input_label(child) or "") <= 45

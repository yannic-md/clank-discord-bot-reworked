import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from discord.ui import TextDisplay

from core.discord_api.limits import MAX_V2_TEXT_DISPLAY_LENGTH, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.describe import (
    SECTION_BUDGET,
    SECTION_EMOJIS,
    Section,
    describe_draft,
    draft_sections,
    fit_lines,
    section_fields,
)
from features.misc.builder.interactive.models import (
    CONDITION_PERMISSIONS,
    MAX_ROLES_PER_ACTION,
    Action,
    ActionType,
    Condition,
    ConditionType,
    MessagePayload,
    PayloadKind,
    Question,
    SelectMode,
)
from tests.interactive.fakes import sample_author, sample_channel

LOCALES = Path(__file__).resolve().parents[2] / "locales"
ROLE_IDS = [1234567890123456000 + number for number in range(60)]  # real roles have 18 or 19 digits
EMBED_FIELD_VALUE, EMBED_FIELD_NAME, EMBED_TOTAL, EMBED_DESCRIPTION = 1024, 256, 6000, 4096


def _more(hidden: int) -> str:
    return f"… +{hidden}"


# ------------------------------------------------------------------ cutting a list short


def test_a_list_that_fits_is_left_alone() -> None:
    lines = ["one", "two", "three"]

    assert fit_lines(lines, _more) == lines
    assert fit_lines([], _more) == []


def test_a_list_that_is_too_long_keeps_whole_lines_and_says_how_many_are_missing() -> None:
    lines = [f"{number}. " + "x" * 40 for number in range(1, 60)]

    fitted = fit_lines(lines, _more)

    assert sum(len(line) + 3 for line in fitted) <= SECTION_BUDGET
    assert fitted[:-1] == lines[: len(fitted) - 1]  # the first ones, uncut
    assert fitted[-1] == _more(len(lines) - (len(fitted) - 1))


def test_a_single_line_that_is_too_long_alone_is_cut() -> None:
    fitted = fit_lines(["y" * 5000], _more)

    assert len(fitted) == 1 and fitted[0].endswith("…") and len(fitted[0]) + 3 <= SECTION_BUDGET


def test_a_cut_list_still_fits_an_embed_field_with_its_quote_marks_and_a_blank_line() -> None:
    lines = fit_lines(["z" * 98 for _ in range(30)], _more)  # every line costs 101 with its quote mark and line break
    sections = [Section("⚙️", "List", lines, inline=True), Section("⚙️", "Next", ["x"], spaced=True)]

    value = section_fields(sections)[0][1]

    assert len(value) <= EMBED_FIELD_VALUE and value.endswith("⠀")  # nothing was cut off the blank line


# ------------------------------------------------------------------ the largest items


def _maximal_conditions() -> list[Condition]:
    return [
        Condition(ConditionType.ROLE_REQUIRED, roles=tuple(ROLE_IDS[:10]), match_all=True),
        Condition(ConditionType.ROLE_FORBIDDEN, roles=tuple(ROLE_IDS[10:20])),
        Condition(ConditionType.PERMISSIONS, permissions=CONDITION_PERMISSIONS),
    ]


def _maximal_actions() -> list[Action]:
    return [
        Action(ActionType.ROLE_ADD, roles=tuple(ROLE_IDS[number * MAX_ROLES_PER_ACTION :][:MAX_ROLES_PER_ACTION]))
        for number in range(5)  # every role in one action only
    ]


@pytest.fixture(params=[(name, language) for name in ("embed", "container") for language in SupportedLanguage])
def screens(request: pytest.FixtureRequest) -> SimpleNamespace:
    name, language = request.param
    arguments = {
        "guild_id": 1,
        "slashcmd_author_id": 2,
        "slashcmd_author": sample_author(),
        "slashcmd_channel": sample_channel(),
        "language": language,
    }
    session = BuilderSession(**arguments) if name == "embed" else ContainerBuilderSession(**arguments)
    return SimpleNamespace(name=name, session=session, views=embed_views if name == "embed" else container_views)


def _assert_fits(view: Any, name: str) -> None:
    """Whatever the screen shows is within Discord's limits for an embed message or a Components V2 message."""
    if name == "embed":
        embeds = view.embeds
        assert sum(len(embed) for embed in embeds) <= EMBED_TOTAL
        for embed in embeds:
            assert len(embed.title or "") <= EMBED_FIELD_NAME and len(embed.description or "") <= EMBED_DESCRIPTION
            assert len(embed.fields) <= 25
            for field in embed.fields:
                assert len(field.name) <= EMBED_FIELD_NAME and 0 < len(field.value) <= EMBED_FIELD_VALUE, field.name
        return

    texts = [child.content for child in view.walk_children() if isinstance(child, TextDisplay)]
    assert all(len(text) <= MAX_V2_TEXT_DISPLAY_LENGTH for text in texts)
    assert sum(len(text) for text in texts) <= MAX_V2_TOTAL_TEXT_LENGTH


def _largest_button(screens: SimpleNamespace) -> ItemDraft:
    button = screens.session.library.new_draft(DraftKind.BUTTON, label="B" * 80, emoji="🎮")
    button.config.actions.extend(_maximal_actions())
    button.config.conditions.extend(_maximal_conditions())
    screens.session.active_item_id = button.id
    return button


def test_the_largest_button_fits_its_screen(screens: SimpleNamespace) -> None:
    _largest_button(screens)

    view = screens.views.InteractiveHubView(screens.session)

    _assert_fits(view, screens.name)


def test_the_conditions_of_the_largest_button_are_cut_short_with_a_note(screens: SimpleNamespace) -> None:
    button = _largest_button(screens)

    sections = draft_sections(screens.session.language, button, placement=None)

    conditions = next(section for section in sections if section.emoji == SECTION_EMOJIS["conditions"])
    assert sum(len(line) + 3 for line in conditions.lines) <= SECTION_BUDGET
    assert conditions.lines[-1].startswith("…")  # something was left out and the last line says so
    actions = next(section for section in sections if section.emoji == SECTION_EMOJIS["actions"])
    assert sum(len(line) + 3 for line in actions.lines) <= SECTION_BUDGET


def test_the_actions_and_conditions_screens_of_the_largest_button_fit(screens: SimpleNamespace) -> None:
    button = _largest_button(screens)
    views = screens.views

    for view in (
        views.ItemActionsView(screens.session, button.id, active_index=0),
        views.ItemConditionsView(screens.session, button.id, active_index=2),
        views.RoleActionView(screens.session, button.id, index=0),
    ):
        _assert_fits(view, screens.name)


def test_a_dropdown_with_all_its_options_fits(screens: SimpleNamespace) -> None:
    select = screens.session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="P" * 100)
    for number in range(25):
        option = select.add_option(f"{number:02d} " + "O" * 94, emoji="🎮", description="D" * 100)
        option.config.actions.extend(_maximal_actions())
    select.config.conditions.extend(_maximal_conditions())
    screens.session.active_item_id = select.id
    views = screens.views

    for view in (
        views.InteractiveHubView(screens.session),
        views.OptionsView(screens.session, select.id, active_key=select.options[0].key),
        views.ItemConditionsView(screens.session, select.id, option_key=select.options[0].key, active_index=0),
        views.ItemActionsView(screens.session, select.id, option_key=select.options[0].key, active_index=0),
    ):
        _assert_fits(view, screens.name)


def test_a_form_with_everything_it_can_hold_fits(screens: SimpleNamespace) -> None:
    form = screens.session.library.new_draft(
        DraftKind.FORM,
        label="F" * 45,
        questions=[Question("Q" * 45, paragraph=True, required=False) for _ in range(5)],
    )
    form.config.actions.extend(_maximal_actions())
    form.config.conditions.extend(_maximal_conditions())
    views = screens.views

    for view in (
        views.FormView(screens.session, form.id),
        views.QuestionsView(screens.session, form.id, active_index=0),
        views.ItemActionsView(screens.session, form.id, active_index=0),
    ):
        _assert_fits(view, screens.name)


def test_a_message_action_with_the_longest_template_name_fits(screens: SimpleNamespace) -> None:
    button = screens.session.library.new_draft(DraftKind.BUTTON, label="x")
    template = MessagePayload("", PayloadKind.EMBED, "T" * 100, [{"title": "x"}])
    action = Action(ActionType.SEND_CHANNEL, payload=template, channel_id=1234567890123456789)

    view = screens.views.MessageActionView(screens.session, button.id, action=action)

    _assert_fits(view, screens.name)


def test_the_text_summary_of_the_largest_button_leaves_room_in_a_components_v2_message() -> None:
    from features.misc.builder.interactive.draft import InteractiveLibrary

    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="x")
    button.config.actions.extend(_maximal_actions())
    button.config.conditions.extend(_maximal_conditions())

    text = describe_draft(SupportedLanguage.GERMAN, button, placement=None, library=library)

    assert len(text) < MAX_V2_TOTAL_TEXT_LENGTH - 1000  # room is left for the heading, the info text and an error box


# ------------------------------------------------------------------ the text of the actions screen


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_description_of_the_actions_screen_names_no_maximum(language: str) -> None:
    # both builders show the same text: it lives in the shared locale of the button and dropdown screens
    shared = json.loads((LOCALES / language / "builder" / "interactive.json").read_text(encoding="utf8"))
    info = shared["screens"]["actions"]

    assert "{max}" not in info["description"] and "{max}" not in info["description_form"]
    assert info["list"]  # the title of the list of actions


@pytest.mark.parametrize(
    "text",
    [
        "y" * 2000,
        "\n".join("z" * 99 for _ in range(20)),
        "{answers} " * 200,
        "{user} " * 280,
        "\n".join(["{answers}"] * 100),
    ],
    ids=["one long line", "many lines", "all answers over and over", "many mentions", "an answers block per line"],
)
def test_a_long_message_with_variables_fits_the_message_screen(screens: SimpleNamespace, text: str) -> None:
    form = screens.session.library.new_draft(
        DraftKind.FORM, label="F" * 45, questions=[Question("Q" * 45) for _ in range(5)]
    )
    button = screens.session.library.new_draft(DraftKind.BUTTON, label="x")
    action = Action(ActionType.SEND_CHANNEL, payload=MessagePayload(text[:2000]), channel_id=1234567890123456789)

    for item in (form, button):  # the form's list of variables is the longer one
        view = screens.views.MessageActionView(screens.session, item.id, action=action)

        _assert_fits(view, screens.name)

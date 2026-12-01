import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from discord import ButtonStyle
from discord.ui import TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.editor.describe import (
    BLANK_LINE,
    BULLET,
    FILLER_FIELD,
    Section,
    describe_draft,
    draft_emoji,
    draft_option,
    draft_sections,
    section_blocks,
    section_field,
    section_fields,
    sections_text,
)
from features.misc.builder.interactive.editor.overview import (
    KIND_BUTTON,
    KIND_EMOJIS,
    KIND_LINK,
    KIND_ROLES,
    KIND_TEXTS,
    kind_options,
)
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    Question,
    SelectMode,
)

LANGUAGE = SupportedLanguage.ENGLISH
LOCALES = Path(__file__).resolve().parents[3] / "locales"


def _names(sections) -> list[str]:  # type: ignore[no-untyped-def]
    return [section.name for section in sections]


def test_a_button_is_summed_up_by_its_place_and_who_may_use_it_then_its_actions() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.actions.append(Action(ActionType.ROLE_ADD, roles=(5,)))
    button.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))

    sections = draft_sections(LANGUAGE, button, placement="Row 1", library=library)

    assert _names(sections) == [
        f"Placed?{BLANK_LINE}",
        "Who can use it",
        "Actions",
    ]  # how it looks is shown by the thing itself
    assert [section.inline for section in sections] == [True, True, False]
    assert sections[0].lines == ["Row 1"] and "<@&5>" in sections[2].lines[0]


def test_what_is_missing_is_said_in_place_of_an_empty_list() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")

    sections = draft_sections(LANGUAGE, button, placement=None, library=library)

    assert sections[0].lines == ["❌"] and sections[1].lines == ["All server members"]
    assert sections[2].lines[0].startswith("No action has been set yet")


def test_a_link_button_has_a_place_and_a_link_but_nothing_else() -> None:
    library = InteractiveLibrary()
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    sections = draft_sections(LANGUAGE, link, placement=None, library=library)

    assert _names(sections) == [f"Placed?{BLANK_LINE}", "Link"] and sections[1].lines == ["https://example.com"]


def test_a_dropdown_is_summed_up_with_its_kind_choices_and_options() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, min_values=1, max_values=2)
    select.add_option("Minecraft")
    select.add_option("Terraria")

    sections = draft_sections(LANGUAGE, select, placement="Row 2", library=library)

    assert _names(sections) == [f"Placed?{BLANK_LINE}", "Who can use it", "Kind", "Choices", "Options (2)"]
    assert sections[3].lines == ["1 to 2"] and len(sections[4].lines) == 2


def test_a_form_is_summed_up_by_who_may_use_it_what_happens_on_submit_and_its_questions() -> None:
    library = InteractiveLibrary()
    form = library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?"), Question("Why?")])

    sections = draft_sections(LANGUAGE, form, placement=None, library=library)

    assert _names(sections) == ["Who can use it", "When submitted", "Questions (2)"]
    assert sections[2].lines == ["1. Name?", "2. Why?"]
    assert [section.spaced for section in sections] == [False, True, True]  # a blank line between the parts
    assert sections[0].inline is False  # alone in the first row


def test_a_summary_as_text_is_its_parts_one_below_the_other() -> None:
    library = InteractiveLibrary()
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    text = describe_draft(LANGUAGE, link, placement="Row 1", library=library)

    assert text.split("\n") == ["`📍` ~ **Placed?** Row 1", "`🔗` ~ **Link:** https://example.com"]


def test_a_part_of_the_summary_fits_an_embed_field() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    sections = draft_sections(LANGUAGE, button, placement=None, library=library)

    for section in sections:
        name, value, _inline = section_field(section)
        assert 0 < len(name) <= 256 and 0 < len(value) <= 1024

    huge = type(sections[0])("⚙️", "Actions", ["x" * 700, "y" * 700])
    assert len(section_field(huge)[1]) == 1024


def test_a_kind_of_item_has_one_emoji_wherever_it_is_shown() -> None:
    library = InteractiveLibrary()
    drafts = {
        KIND_LINK: library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com"),
        KIND_BUTTON: library.new_draft(DraftKind.BUTTON, label="Gamer"),
        KIND_TEXTS: library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS),
        KIND_ROLES: library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES),
    }

    for kind, draft in drafts.items():
        assert draft_emoji(draft) == KIND_EMOJIS[kind]
        assert draft_option(LANGUAGE, draft, default=False, placed=False).emoji.name == KIND_EMOJIS[kind]  # type: ignore[union-attr]
    assert [str(option.emoji) for option in kind_options(LANGUAGE, list(drafts))] == [KIND_EMOJIS[k] for k in drafts]


# ------------------------------------------------------------------ the screen of a form


def test_the_embed_builder_explains_a_form_and_lists_its_parts_as_fields() -> None:
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    form = session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])

    view = embed_views.FormView(session, form.id)

    assert view.info_embed.title == "✏️ ~ Edit form" and "`Apply`" in (view.info_embed.description or "")
    assert [field.name for field in view.info_embed.fields] == [
        "`🔐` - Who can use it",
        "`⚙️` - When submitted",
        "`❓` - Questions (1)",
    ]
    assert (view.info_embed.description or "").endswith(f"\n{BLANK_LINE}")  # a blank line below the info text
    values = [field.value or "" for field in view.info_embed.fields]
    assert values[0].endswith(BLANK_LINE) and values[1].endswith(BLANK_LINE) and not values[2].endswith(BLANK_LINE)


def test_the_container_builder_explains_a_form_above_its_summary() -> None:
    session = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    form = session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])

    view = container_views.FormView(session, form.id)

    text = "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))
    assert text.startswith("### ✏️ ~ Edit form") and "`Apply`" in text
    assert text.count("### ") == 1  # no second heading for the same thing


# ------------------------------------------------------------------ the questions of the modals


def _questions(node: object, path: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Every modal question of a locale file: a text that starts with its emoji and ` ~ `."""
    if isinstance(node, dict):
        return [found for key, value in node.items() for found in _questions(value, (*path, key))]
    if isinstance(node, str) and path[:1] == ("modals",) and " ~ " in node[:8]:
        return [(".".join(path), node)]
    return []


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_modal_question_has_its_own_emoji_that_is_not_a_question_mark(language: str) -> None:
    found = 0
    for file in sorted((LOCALES / language / "builder").glob("*.json")):
        for path, text in _questions(json.loads(file.read_text(encoding="utf8"))):
            found += 1
            emoji = text.split(" ~ ", 1)[0]
            assert emoji not in ("❓", "❔"), (file.name, path)
            # Discord counts the label of a modal field in UTF-16 units: an emoji takes up to four of them.
            assert len(text.encode("utf-16-le")) // 2 <= 45, (file.name, path, text)
    assert found > 40


def test_the_same_question_has_the_same_emoji_in_every_language() -> None:
    for file in sorted((LOCALES / "de" / "builder").glob("*.json")):
        german = dict(_questions(json.loads(file.read_text(encoding="utf8"))))
        english = dict(_questions(json.loads((LOCALES / "en" / "builder" / file.name).read_text(encoding="utf8"))))
        assert {path: text.split(" ~ ")[0] for path, text in german.items()} == {
            path: text.split(" ~ ")[0] for path, text in english.items()
        }


def test_a_single_line_part_of_a_text_summary_sits_behind_its_name() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    text = describe_draft(LANGUAGE, select, placement="Row 2", library=library)

    assert "`📍` ~ **Placed?** Row 2" in text
    assert "`🔐` ~ **Who can use it:** All server members" in text


def test_how_an_element_looks_is_not_part_of_the_summary() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮", style=ButtonStyle.success)
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    for draft in (button, select):
        text = describe_draft(LANGUAGE, draft, placement=None, library=library)
        assert "Appearance" not in text and "🎨" not in text and "Gamer" not in text and "Games" not in text


def test_the_emoji_of_a_field_is_in_a_code_span_and_its_text_is_quoted_line_by_line() -> None:
    section = Section("📍", "Placement", ["Row 1", "second line"], inline=True)

    name, value, inline = section_field(section)

    assert name == "`📍` - Placement" and value == "> Row 1\n> second line" and inline is True


def test_a_spaced_part_gets_its_blank_line_from_the_row_above_it() -> None:
    place = Section("📍", "Placement", ["Row 1"], inline=True)
    who = Section("🔐", "Who", ["everyone"], inline=True)
    actions = Section("⚙️", "Actions", ["1. first"], spaced=True)

    fields = section_fields([place, who, actions])

    assert [name for name, _value, _inline in fields] == ["`📍` - Placement", "`🔐` - Who", "`⚙️` - Actions"]
    assert fields[0][1] == f"> Row 1\n{BLANK_LINE}" and fields[1][1] == f"> everyone\n{BLANK_LINE}"
    assert fields[2][1] == "> 1. first"  # the field itself starts with its text, the line sits above its name
    assert BLANK_LINE == "\u2800"  # a braille blank, not a plain space that Discord would drop


def test_a_spaced_part_after_a_full_width_part_spaces_only_that_one() -> None:
    options = Section("🧩", "Options", ["1. a"])
    other = Section("⚙️", "Actions", ["1. b"], spaced=True)

    fields = section_fields([Section("📍", "Placement", ["x"], inline=True), options, other])

    assert fields[0][1] == "> x"  # an inline part before a full-width one is not in the row above
    assert fields[1][1] == f"> 1. a\n{BLANK_LINE}" and fields[2][1] == "> 1. b"


def test_nothing_is_spaced_when_no_part_asks_for_it_or_it_comes_first() -> None:
    plain = [Section("📍", "Placement", ["x"], inline=True), Section("🔐", "Who", ["y"], inline=True)]

    assert [value for _name, value, _inline in section_fields(plain)] == ["> x", "> y"]
    assert section_fields([Section("⚙️", "Actions", ["z"], spaced=True)])[0][1] == "> z"
    assert section_fields([]) == []
    long = Section("⚙️", "A", ["x" * 2000])
    assert len(section_fields([Section("📍", "P", ["x" * 2000], inline=True), long, long])[0][1]) == 1024


def test_what_asks_for_a_blank_line_and_the_text_summary_uses_a_plain_empty_line() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    form = library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])

    def spaced(draft: ItemDraft) -> list[str]:
        return [
            section.name for section in draft_sections(LANGUAGE, draft, placement=None, library=library) if section.spaced
        ]

    assert spaced(button) == ["Actions"]
    assert spaced(select) == ["Kind", "Options (0)"]  # after the place and who may use it - and after the kind
    assert spaced(form) == ["When submitted", "Questions (1)"]  # the form has one question
    assert BLANK_LINE not in describe_draft(LANGUAGE, button, placement=None, library=library)


def test_the_text_of_a_summary_leaves_an_empty_line_above_a_spaced_part_only() -> None:
    sections = [
        Section("🎯", "Type", ["Add roles"], inline=True),
        Section("🎭", "Roles", ["<@&1>", "<@&2>"], spaced=True),
        Section("📢", "Channel", ["<#7>"]),
    ]

    lines = sections_text(sections)

    assert lines == ["`🎯` ~ **Type:** Add roles", "", "`🎭` ~ **Roles:**", "> <@&1>", "> <@&2>", "`📢` ~ **Channel:** <#7>"]
    assert sections_text([Section("🎭", "Roles", ["x"], spaced=True)])[0] != ""  # nothing above the first part


def test_several_conditions_are_told_apart_by_a_bullet_each() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.conditions[:] = [
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
        Condition(ConditionType.PERMISSIONS, permissions=("manage_roles",)),
    ]

    sections = draft_sections(LANGUAGE, button, placement=None, library=library)
    conditions = next(section for section in sections if section.name == "Who can use it")

    assert len(conditions.lines) == 3 and all(line.startswith(f"{BULLET} ") for line in conditions.lines)
    assert "Once per person" in conditions.lines[0] and "MANAGE ROLES" in conditions.lines[2]
    field = section_field(conditions)[1]
    assert field.splitlines() == [f"> {line}" for line in conditions.lines]  # a quote and a bullet in every line
    assert BULLET in describe_draft(LANGUAGE, button, placement=None, library=library)


def test_no_conditions_is_not_a_list_and_gets_no_bullet() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")

    conditions = next(
        s for s in draft_sections(LANGUAGE, button, placement=None, library=library) if s.name == "Who can use it"
    )

    assert conditions.lines == ["All server members"]


def test_a_dropdown_and_a_form_list_their_conditions_with_bullets_too() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    form = library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])
    for draft in (select, form):
        draft.config.conditions[:] = [Condition(ConditionType.ONCE_PER_USER), Condition(ConditionType.COOLDOWN, amount=5)]

        sections = draft_sections(LANGUAGE, draft, placement=None, library=library)
        lines = next(section for section in sections if section.name == "Who can use it").lines

        assert [line.startswith(BULLET) for line in lines] == [True, True]


@pytest.mark.parametrize(
    "condition",
    [
        Condition(ConditionType.ROLE_REQUIRED, roles=(1,)),
        Condition(ConditionType.ROLE_REQUIRED, roles=(1, 2), match_all=True),
        Condition(ConditionType.ROLE_FORBIDDEN, roles=(3,)),
    ],
)
def test_conditions_with_a_role_take_a_row_of_their_own(condition: Condition) -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.conditions[:] = [Condition(ConditionType.ONCE_PER_USER), condition]  # one role is enough

    conditions = next(
        s for s in draft_sections(LANGUAGE, button, placement=None, library=library) if s.name == "Who can use it"
    )

    assert conditions.inline is False


@pytest.mark.parametrize(
    "condition",
    [
        Condition(ConditionType.PERMISSIONS, permissions=("manage_roles",)),  # a permission to manage roles is no role
        Condition(ConditionType.ONCE_PER_USER),
        Condition(ConditionType.COOLDOWN, amount=5),
        Condition(ConditionType.ACCOUNT_AGE, amount=7),
        Condition(ConditionType.MEMBER_AGE, amount=7),
    ],
)
def test_the_other_conditions_stay_beside_the_placement(condition: Condition) -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.conditions[:] = [condition]

    conditions = next(
        s for s in draft_sections(LANGUAGE, button, placement=None, library=library) if s.name == "Who can use it"
    )

    assert conditions.inline is True


def test_a_dropdown_and_a_form_with_a_role_condition_give_it_a_row_too() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    form = library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])
    for draft in (select, form):
        draft.config.conditions[:] = [Condition(ConditionType.ROLE_FORBIDDEN, roles=(3,))]

        sections = draft_sections(LANGUAGE, draft, placement=None, library=library)

        assert next(section for section in sections if section.name == "Who can use it").inline is False


def test_conditions_with_a_role_ask_for_a_blank_line_above_their_name_like_the_actions() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.conditions[:] = [Condition(ConditionType.ROLE_REQUIRED, roles=(1,))]

    sections = draft_sections(LANGUAGE, button, placement=None, library=library)

    assert [section.name for section in sections if section.spaced] == ["Who can use it", "Actions"]
    button.config.conditions[:] = [Condition(ConditionType.COOLDOWN, amount=5)]
    plain = draft_sections(LANGUAGE, button, placement=None, library=library)
    assert [section.name for section in plain if section.spaced] == ["Actions"]  # beside the placement: no gap needed


def test_the_blank_line_above_the_conditions_ends_the_field_right_above_them() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS)
    select.add_option("Red")
    select.config.conditions[:] = [Condition(ConditionType.ROLE_FORBIDDEN, roles=(3,))]

    sections = draft_sections(LANGUAGE, select, placement=None, library=library)
    fields = section_fields(sections)
    names = [section.name for section in sections]
    above = fields[names.index("Who can use it") - 1][1]

    assert above.endswith(BLANK_LINE)  # the placement
    assert not fields[-1][1].endswith(BLANK_LINE)  # nothing follows the options


# ------------------------------------------------------------------ the place first, rows of fields as Discord lays them out


def _embed_hub_fields(draft_kind: DraftKind, **fields: object):  # type: ignore[no-untyped-def]
    """The fields the embed builder shows for a new element of this kind."""
    from unittest.mock import MagicMock

    from features.misc.builder.embed.session import BuilderSession
    from features.misc.builder.embed.views.interactive import InteractiveHubView

    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    draft = session.library.new_draft(draft_kind, **fields)
    if draft.is_select:
        draft.add_option("Minecraft")
        draft.add_option("Terraria")
    session.active_item_id = draft.id
    return draft, InteractiveHubView(session).info_embed.fields


def test_the_place_is_the_first_field_of_every_kind_of_element() -> None:
    for kind, fields in (
        (DraftKind.BUTTON, {"label": "Gamer"}),
        (DraftKind.LINK, {"label": "Docs", "url": "https://example.com"}),
        (DraftKind.SELECT, {"mode": SelectMode.STRINGS, "placeholder": "Games"}),
    ):
        _draft, embed_fields = _embed_hub_fields(kind, **fields)

        assert embed_fields[0].name == f"`📍` - Placed?{BLANK_LINE}", kind


def test_a_link_button_shows_where_it_sits_before_where_it_leads() -> None:
    _draft, fields = _embed_hub_fields(DraftKind.LINK, label="Docs", url="https://example.com")

    assert [field.name for field in fields] == [f"`📍` - Placed?{BLANK_LINE}", "`🔗` - Link"]
    assert fields[1].value == "> https://example.com"


def test_a_dropdown_starts_with_the_place_and_who_may_use_it_like_a_button() -> None:
    draft, fields = _embed_hub_fields(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    _button, button_fields = _embed_hub_fields(DraftKind.BUTTON, label="Gamer")

    assert [field.name for field in fields[:2]] == [field.name for field in button_fields[:2]]
    assert [field.name for field in fields[:2]] == [f"`📍` - Placed?{BLANK_LINE}", "`🔐` - Who can use it"]
    assert [field.inline for field in fields[:2]] == [True, True]
    assert draft.is_select


def test_a_blank_line_follows_the_first_two_rows_of_a_dropdown() -> None:
    _draft, fields = _embed_hub_fields(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    by_name = {field.name: field for field in fields}
    for name in (f"`📍` - Placed?{BLANK_LINE}", "`🔐` - Who can use it", "`🔽` - Kind", "`☑️` - Choices"):
        assert (by_name[name].value or "").endswith(BLANK_LINE), name
    assert not (by_name["`🧩` - Options (2)"].value or "").endswith(BLANK_LINE)  # nothing follows the options


def test_the_kind_and_the_choices_sit_in_a_row_as_wide_as_the_first_row() -> None:
    _draft, fields = _embed_hub_fields(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    assert [(field.name, field.inline) for field in fields] == [
        (f"`📍` - Placed?{BLANK_LINE}", True),
        ("`🔐` - Who can use it", True),
        (FILLER_FIELD[0], True),  # the third column of the first row ...
        ("`🔽` - Kind", True),
        ("`☑️` - Choices", True),
        (FILLER_FIELD[0], True),  # ... and of the second: both rows have the same three columns
        ("`🧩` - Options (2)", False),
    ]


def test_every_row_of_inline_fields_of_a_dropdown_has_three_fields_so_that_their_spacing_is_the_same() -> None:
    _draft, fields = _embed_hub_fields(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    inline_run = [field.name for field in fields[: next(i for i, field in enumerate(fields) if not field.inline)]]
    rows = [inline_run[start : start + 3] for start in range(0, len(inline_run), 3)]  # three to a row, as Discord does

    assert [len(row) for row in rows] == [3, 3]
    assert rows[0][2] == rows[1][2] == FILLER_FIELD[0]  # the empty column is on the same side in both


def test_the_first_row_of_a_button_keeps_its_two_fields() -> None:
    _draft, fields = _embed_hub_fields(DraftKind.BUTTON, label="Gamer")

    assert [(field.name, field.inline) for field in fields[:2]] == [
        (f"`📍` - Placed?{BLANK_LINE}", True),
        ("`🔐` - Who can use it", True),
    ]
    assert FILLER_FIELD[0] not in [field.name for field in fields]  # only the dropdown pads its rows


def test_a_dropdown_with_a_role_condition_gives_it_a_row_and_pads_the_second_row() -> None:
    from unittest.mock import MagicMock

    from features.misc.builder.embed.session import BuilderSession
    from features.misc.builder.embed.views.interactive import InteractiveHubView

    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")
    select.config.conditions[:] = [Condition(ConditionType.ROLE_REQUIRED, roles=(3,))]
    session.active_item_id = select.id

    fields = InteractiveHubView(session).info_embed.fields

    assert [(field.name, field.inline) for field in fields] == [
        (f"`📍` - Placed?{BLANK_LINE}", True),  # alone in its row: nothing to line up with
        ("`🔐` - Who can use it", False),  # role mentions are long: a row of its own
        ("`🔽` - Kind", True),
        ("`☑️` - Choices", True),
        (FILLER_FIELD[0], True),
        ("`🧩` - Options (1)", False),
    ]
    named = [field for field in fields if field.name != FILLER_FIELD[0]]
    assert all((field.value or "").endswith(BLANK_LINE) for field in named[:4])  # a blank line above each new row
    assert not (named[4].value or "").endswith(BLANK_LINE)


def test_the_text_summary_of_a_dropdown_follows_the_same_order_with_empty_lines() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")

    lines = describe_draft(LANGUAGE, select, placement="Row 1", library=library).split("\n")

    markers = [line.split("**")[1] if "**" in line else line for line in lines]
    assert markers[:2] == ["Placed?", "Who can use it:"]
    assert lines[2] == "" and markers[3] == "Kind:" and markers[4] == "Choices:"
    assert lines[5] == "" and markers[6] == "Options (1):"


def test_only_a_padded_row_of_two_is_filled_up_when_nothing_inline_follows() -> None:
    padded = [Section("📍", "A", ["a"], inline=True, padded=True), Section("🔐", "B", ["b"], inline=True)]
    plain = [Section("📍", "A", ["a"], inline=True), Section("🔐", "B", ["b"], inline=True)]
    lone = [Section("📍", "A", ["a"], inline=True, padded=True)]
    three = [Section("📍", name, [name], inline=True, padded=True) for name in "ABC"]

    assert [name for name, _value, _inline in section_fields(padded)][-1] == FILLER_FIELD[0]
    assert FILLER_FIELD[0] not in [name for name, _value, _inline in section_fields(plain)]
    assert len(section_fields(lone)) == 1 and len(section_fields(three)) == 3  # a lone part and a full row stay as they are


def test_a_filler_completes_a_row_that_is_not_full_before_a_spaced_part_that_is_inline_too() -> None:
    first = Section("📍", "A", ["a"], inline=True)
    second = Section("🔐", "B", ["b"], inline=True)
    third = Section("🔽", "C", ["c"], inline=True, spaced=True)
    fourth = Section("☑️", "D", ["d"], inline=True)

    fields = section_fields([first, second, third, fourth])

    assert [name for name, _value, _inline in fields] == ["`📍` - A", "`🔐` - B", FILLER_FIELD[0], "`🔽` - C", "`☑️` - D"]
    assert fields[0][1].endswith(BLANK_LINE) and fields[1][1].endswith(BLANK_LINE)
    assert not fields[3][1].endswith(BLANK_LINE)
    assert FILLER_FIELD[0].strip("​") == "" and FILLER_FIELD[0] != ""  # empty to look at, not empty for Discord


def test_a_full_row_needs_no_filler() -> None:
    parts = [Section("📍", name, [name], inline=True) for name in "ABC"]

    fields = section_fields([*parts, Section("🔽", "D", ["d"], inline=True, spaced=True)])

    assert FILLER_FIELD[0] not in [name for name, _value, _inline in fields] and len(fields) == 4
    assert all(value.endswith(BLANK_LINE) for _name, value, _inline in fields[:3])


def test_a_part_that_is_not_inline_ends_its_row_by_itself() -> None:
    fields = section_fields(
        [
            Section("📍", "A", ["a"], inline=True),
            Section("🔽", "B", ["b"], spaced=True),
            Section("☑️", "C", ["c"], inline=True),
        ]
    )

    assert len(fields) == 3 and FILLER_FIELD[0] not in [name for name, _value, _inline in fields]
    assert fields[0][1].endswith(BLANK_LINE) and not fields[1][1].endswith(BLANK_LINE)


def test_rows_are_counted_from_the_first_part_like_discord_lays_them_out() -> None:
    inline = [Section("📍", name, [name], inline=True) for name in "ABCD"]  # three side by side, then one
    fields = section_fields([*inline, Section("🔽", "E", ["e"], spaced=True)])

    assert [value.endswith(BLANK_LINE) for _name, value, _inline in fields[:4]] == [False, False, False, True]


# ------------------------------------------------------------------ the title and the lists of a text summary


def test_the_title_of_a_part_has_a_colon_unless_the_name_is_a_question() -> None:
    assert sections_text([Section("🔐", "Who can use it", ["everyone"])]) == ["`🔐` ~ **Who can use it:** everyone"]
    assert sections_text([Section("📍", "Placed?", ["row 1"])]) == ["`📍` ~ **Placed?** row 1"]


def test_the_blank_character_that_widens_an_embed_field_is_not_in_a_text() -> None:
    wide = Section("📍", f"Placed?{BLANK_LINE}", ["row 1"], inline=True)

    assert sections_text([wide]) == ["`📍` ~ **Placed?** row 1"]
    assert section_field(wide)[0].endswith(f"Placed?{BLANK_LINE}")  # the embed keeps it: that is what it is for


@pytest.mark.parametrize("language", [SupportedLanguage.GERMAN, LANGUAGE])
def test_the_placement_of_a_text_summary_is_a_question_without_a_blank_character(language: SupportedLanguage) -> None:
    button = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="Gamer")

    line = sections_text(draft_sections(language, button, placement="Row 1"))[0]

    assert BLANK_LINE not in line and "?:" not in line


def test_a_list_with_one_entry_is_still_below_its_name_but_one_line_of_text_is_not() -> None:
    entry = Section("🔐", "Who can use it", [f"{BULLET} Once per person"], listed=True)
    text = Section("🔐", "Who can use it", ["everyone"])

    assert sections_text([entry]) == ["`🔐` ~ **Who can use it:**", f"> {BULLET} Once per person"]
    assert sections_text([text]) == ["`🔐` ~ **Who can use it:** everyone"]


def test_conditions_actions_options_and_questions_are_lists_only_once_there_is_something_in_them() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick")
    form = library.new_draft(DraftKind.FORM, label="Apply")

    def listed(draft: ItemDraft) -> dict[str, bool]:
        return {
            section.emoji: section.listed for section in draft_sections(LANGUAGE, draft, placement=None, library=library)
        }

    assert not any(listed(button).values()) and not any(listed(select).values()) and not any(listed(form).values())

    button.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))
    button.config.actions.append(Action(ActionType.ROLE_ADD, roles=(5,)))
    select.add_option("Red")
    form.questions.append(Question("Name?"))
    form.config.actions.append(Action(ActionType.ROLE_ADD, roles=(5,)))

    assert [section.listed for section in draft_sections(LANGUAGE, button, placement=None, library=library)] == [
        False,
        True,
        True,
    ]  # placement, conditions, actions
    assert [name for name, flag in listed(select).items() if flag] == ["🧩"]
    assert sorted(flag for flag in listed(form).values()) == [False, True, True]  # the conditions are none yet


def test_a_text_summary_shows_a_list_of_one_below_its_name() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.actions.append(Action(ActionType.ROLE_ADD, roles=(5,)))

    lines = describe_draft(LANGUAGE, button, placement=None, library=library).split("\n")

    index = next(number for number, line in enumerate(lines) if "**Actions:**" in line)
    assert lines[index].endswith("**Actions:**") and lines[index + 1].startswith("> 1. ")


def test_what_asks_for_a_divider_and_what_does_not() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick")
    form = library.new_draft(DraftKind.FORM, label="Apply")

    def divided(draft: ItemDraft) -> list[str]:
        sections = draft_sections(LANGUAGE, draft, placement=None, library=library)
        return [section.name for section in sections if section.divided]

    assert divided(button) == ["Actions"]
    assert divided(link) == ["Link"]
    assert divided(select) == ["Kind", "Options (0)"]  # the kind starts after the placement; the choices go with it
    assert divided(form) == []


def test_the_parts_of_a_summary_are_grouped_into_the_texts_between_the_dividers() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick")

    blocks = section_blocks(draft_sections(LANGUAGE, select, placement=None, library=library))

    assert [[section.name for section in block] for block in blocks] == [
        [f"Placed?{BLANK_LINE}", "Who can use it"],
        ["Kind", "Choices"],
        ["Options (0)"],
    ]
    assert section_blocks([]) == []
    assert [len(block) for block in section_blocks([Section("📍", "A", ["a"]), Section("🔽", "B", ["b"])])] == [2]


def test_blank_lines_between_parts_of_a_text_can_be_switched_off() -> None:
    parts = [Section("📍", "A", ["a"]), Section("🔽", "B", ["b"], spaced=True)]

    assert sections_text(parts) == ["`📍` ~ **A:** a", "", "`🔽` ~ **B:** b"]
    assert sections_text(parts, spaced=False) == ["`📍` ~ **A:** a", "`🔽` ~ **B:** b"]


def test_the_fields_of_an_embed_do_not_know_about_dividers_or_lists() -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    button.config.actions.append(Action(ActionType.ROLE_ADD, roles=(5,)))
    sections = draft_sections(LANGUAGE, button, placement=None, library=library)

    plain = [replace(section, divided=False, listed=False) for section in sections]

    assert section_fields(sections) == section_fields(plain)

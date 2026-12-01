import pytest
from discord.ui import ActionRow, Button, Container, Select, Separator, TextDisplay

from core.discord_api.limits import MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH
from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item
from features.misc.builder.container.views import interactive as views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.describe import BULLET, describe_action, describe_condition
from features.misc.builder.interactive.models import (
    MAX_ACTIONS_PER_ITEM,
    Action,
    ActionType,
    Condition,
    ConditionType,
    SelectMode,
)
from tests.interactive.fakes import sample_author, sample_channel
from tests.interactive.screen_support import AnyView, text_of

EN, DE = SupportedLanguage.ENGLISH, SupportedLanguage.GERMAN
DIVIDER = "---"


def _session(language: SupportedLanguage = EN) -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=sample_author(),
        slashcmd_channel=sample_channel(),
        language=language,
    )


def _screen(session: ContainerBuilderSession, draft: ItemDraft) -> views.InteractiveHubView:
    session.active_item_id = draft.id
    return views.InteractiveHubView(session)


def _parts(view: AnyView) -> list[str]:
    """The texts of the info box, in order; a divider line between two of them is "---"."""
    box = next(child for child in view.children if isinstance(child, Container))
    return [DIVIDER if isinstance(child, Separator) else text_of(child) for child in box.children]


def _text(view: AnyView) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def _button(session: ContainerBuilderSession, **kwargs: object) -> ItemDraft:
    return session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮", **kwargs)


def _dropdown(session: ContainerBuilderSession, options: int = 1) -> ItemDraft:
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick")
    for number in range(options):
        select.add_option(f"Option {number + 1}")
    return select


# ------------------------------------------------------------------ the text above the parts


@pytest.mark.parametrize("language", [EN, DE])
def test_one_blank_line_follows_the_info_text(language: SupportedLanguage) -> None:
    session = _session(language)
    drafts = [
        _button(session),
        _dropdown(session),
        session.library.new_draft(DraftKind.LINK, label="Docs", url="https://x.io"),
    ]

    for draft in drafts:
        lines = _parts(_screen(session, draft))[0].split("\n")
        assert lines[0].startswith("### ") and lines[1].startswith("› ")
        assert lines[2] == "" and lines[3].startswith("`")  # one empty line, then the first part
        assert "⠀" not in "\n".join(lines)  # the blank character an embed needs to keep its fields apart


@pytest.mark.parametrize("language", [EN, DE])
def test_how_an_element_looks_is_not_summed_up(language: SupportedLanguage) -> None:
    session = _session(language)
    label = "Appearance" if language is EN else "Aussehen"
    drafts = [
        _button(session),
        _dropdown(session),
        session.library.new_draft(DraftKind.LINK, label="Docs", url="https://x.io"),
    ]

    for draft in drafts:
        text = _text(_screen(session, draft))
        assert f"**{label}:**" not in text and "🎨" not in text


def test_the_button_to_change_how_it_looks_stays() -> None:
    session = _session()
    gamer = _button(session)

    view = _screen(session, gamer)

    assert any(isinstance(child, Button) and child.label == "Look" for child in view.walk_children())


@pytest.mark.parametrize(("language", "name"), [(EN, "Placed?"), (DE, "Platziert?")])
def test_the_placement_has_no_blank_character_and_no_colon(language: SupportedLanguage, name: str) -> None:
    session = _session(language)
    gamer = _button(session)

    first = _parts(_screen(session, gamer))[0]

    line = next(line for line in first.split("\n") if "📍" in line)
    assert "⠀" not in line
    assert line.startswith(f"`📍` ~ **{name}** ")  # the question mark ends the name; nothing follows it but the text


def test_a_name_that_is_no_question_still_has_its_colon() -> None:
    session = _session()

    first = _parts(_screen(session, _button(session)))[0]

    assert "`🔐` ~ **Who can use it:** " in first


# ------------------------------------------------------------------ the parts of a button


def test_a_button_has_what_it_is_above_a_divider_and_its_actions_below() -> None:
    session = _session()
    gamer = _button(session)
    place_item(session, gamer, "new_row:root")

    head, divider, actions = _parts(_screen(session, gamer))

    assert divider == DIVIDER
    assert "Placed?" in head and "Who can use it" in head and "Actions" not in head
    assert actions.startswith("`⚙️` ~ **Actions:**")


def test_the_conditions_and_the_actions_start_on_the_next_line_as_soon_as_there_is_one() -> None:
    session = _session()
    gamer = _button(session)

    none_set = _parts(_screen(session, gamer))
    assert "**Who can use it:** All server members" in none_set[0]  # nothing set: the text stays behind the name
    assert none_set[2].startswith("`⚙️` ~ **Actions:** No action has been set yet")

    once, add = Condition(ConditionType.ONCE_PER_USER), Action(ActionType.ROLE_ADD, roles=(3,))
    gamer.config.conditions.append(once)
    gamer.config.actions.append(add)
    set_up = _parts(_screen(session, gamer))

    assert set_up[0].endswith(f"**Who can use it:**\n> {BULLET} {describe_condition(EN, once)}")
    assert set_up[2] == f"`⚙️` ~ **Actions:**\n> 1. {describe_action(EN, add)}"


def test_a_role_in_the_conditions_does_the_same() -> None:
    session = _session()
    gamer = _button(session)
    needs = Condition(ConditionType.ROLE_REQUIRED, roles=(4, 5))
    gamer.config.conditions.append(needs)

    head = _parts(_screen(session, gamer))[0]

    assert f"**Who can use it:**\n> {BULLET} {describe_condition(EN, needs)}" in head
    assert "\n\n`🔐`" not in head  # no blank line above it: the parts of one text follow each other


def test_several_conditions_and_actions_are_lists() -> None:
    session = _session()
    gamer = _button(session)
    gamer.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))
    gamer.config.conditions.append(Condition(ConditionType.ACCOUNT_AGE, amount=3))
    add, remove = Action(ActionType.ROLE_ADD, roles=(3,)), Action(ActionType.ROLE_REMOVE, roles=(4,))
    gamer.config.actions.extend([add, remove])

    head, _divider, actions = _parts(_screen(session, gamer))

    assert head.count(f"\n> {BULLET} ") == 2
    assert actions.split("\n")[1:] == [f"> 1. {describe_action(EN, add)}", f"> 2. {describe_action(EN, remove)}"]


def test_the_element_is_not_in_the_info_box_but_disabled_by_the_place_button() -> None:
    session = _session()
    gamer = _button(session)

    view = _screen(session, gamer)

    box = next(child for child in view.children if isinstance(child, Container))
    assert not any(isinstance(child, ActionRow) for child in box.children)
    row = view.children[-1]
    assert isinstance(row, ActionRow)
    preview, place = row.children
    assert isinstance(preview, Button) and isinstance(place, Button)
    emoji = preview.emoji
    assert (preview.label, emoji.name if emoji else None, preview.disabled) == ("Gamer", "🎮", True)
    assert place.label == "Place" and not place.disabled
    assert row.children.index(preview) < row.children.index(place)  # to the left of it


def test_the_info_text_says_where_the_preview_is() -> None:
    session = _session()

    for language, hint in (
        (EN, 'bottom left, next to the "Place" button'),
        (DE, 'unten links neben dem "Platzieren" Button'),
    ):
        session.language = language
        assert hint in _parts(_screen(session, _button(session)))[0]


# ------------------------------------------------------------------ a link button


def test_the_link_comes_after_the_divider_and_the_button_is_disabled_by_place() -> None:
    session = _session()
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _screen(session, link)

    head, divider, text = _parts(view)
    assert divider == DIVIDER and "Placed?" in head and "Link" not in head
    assert text == "`🔗` ~ **Link:** https://example.com"
    preview, place = view.children[-1].children  # type: ignore[attr-defined]
    assert preview.url == "https://example.com" and preview.disabled and place.label == "Place"


def test_a_link_button_has_neither_actions_nor_conditions_nor_a_second_row_of_controls() -> None:
    session = _session()
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _screen(session, link)

    text = _text(view)
    assert "Actions" not in text and "Who can use it" not in text
    labels = [child.label for child in view.walk_children() if isinstance(child, Button)]
    assert labels[:3] == ["Back", "Look", "Delete button"]


# ------------------------------------------------------------------ a dropdown


def test_a_dropdown_has_a_divider_before_its_kind_and_after_its_choices() -> None:
    session = _session()
    pick = _dropdown(session, options=2)

    head, first, kind, second, options = _parts(_screen(session, pick))

    assert (first, second) == (DIVIDER, DIVIDER)
    assert "Placed?" in head and "Who can use it" in head and "Kind" not in head
    assert kind.split("\n")[0].startswith("`🔽` ~ **Kind:**") and kind.split("\n")[1].startswith("`☑️` ~ **Choices:**")
    assert options.startswith("`🧩` ~ **Options (2):**\n> 1. Option 1") and "Kind" not in options


def test_a_dropdown_has_no_preview_by_the_place_button() -> None:
    session = _session()
    pick = _dropdown(session)

    view = _screen(session, pick)

    row = view.children[-1]
    assert isinstance(row, ActionRow) and [child.label for child in row.children] == ["Place"]  # type: ignore[attr-defined]
    assert not any(isinstance(child, Select) and child.placeholder == "Pick" for child in view.walk_children())


def test_the_options_start_on_the_next_line_even_when_there_is_just_one() -> None:
    session = _session()
    pick = _dropdown(session, options=1)

    options = _parts(_screen(session, pick))[4]

    assert options.split("\n")[0] == "`🧩` ~ **Options (1):**" and options.split("\n")[1].startswith("> 1. ")


def test_no_options_yet_stay_behind_the_name() -> None:
    session = _session()
    pick = _dropdown(session, options=0)

    options = _parts(_screen(session, pick))[4]

    assert "\n" not in options and options.startswith("`🧩` ~ **Options (0):** ")


# ------------------------------------------------------------------ what Discord allows


@pytest.mark.parametrize("language", [EN, DE])
def test_every_text_exists_in_every_language(language: SupportedLanguage) -> None:
    session = _session(language)
    gamer = _button(session)
    gamer.config.conditions.append(Condition(ConditionType.COOLDOWN, amount=60))
    gamer.config.actions.append(Action(ActionType.ROLE_ADD, roles=(3,)))
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://x.io")

    for draft in (gamer, link, _dropdown(session)):
        view = _screen(session, draft)
        assert "builder." not in _text(view)
        assert not any("builder." in (child.label or "") for child in view.walk_children() if isinstance(child, Button))


def test_the_fullest_screens_stay_within_the_limits_of_a_message() -> None:
    session = _session()
    roles = tuple(range(100000000000000000, 100000000000000025))
    gamer = _button(session)
    gamer.config.conditions.extend(
        [
            Condition(ConditionType.ROLE_REQUIRED, roles=roles),
            Condition(ConditionType.ROLE_FORBIDDEN, roles=roles),
            Condition(ConditionType.COOLDOWN, amount=600),
        ]
    )
    gamer.config.actions.extend(Action(ActionType.ROLE_ADD, roles=roles) for _ in range(MAX_ACTIONS_PER_ITEM))
    pick = _dropdown(session, options=25)
    pick.config.conditions.extend(gamer.config.conditions)
    for number in range(25):
        pick.options[number].label = f"Option {number} " + "x" * 80

    for draft in (gamer, pick):
        place_item(session, draft, "new_row:root")
        view = _screen(session, draft)
        assert len(_text(view)) <= MAX_V2_TOTAL_TEXT_LENGTH, draft.kind
        assert sum(1 for _ in view.walk_children()) <= MAX_V2_TOTAL_COMPONENTS
        view.to_components()

from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import ActionRow, Button, Select, TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary, ItemDraft
from features.misc.builder.interactive.editor.describe import BLANK_LINE, BULLET, BULLET_ACTIVE, draft_sections
from features.misc.builder.interactive.models import SelectMode
from tests.interactive.screen_support import AnyView, find_button, only

LANGUAGE = SupportedLanguage.ENGLISH
DE = SupportedLanguage.GERMAN


# ------------------------------------------------------------------ how many may be chosen


def _choice(language: SupportedLanguage, minimum: int, maximum: int, options: int = 5) -> str:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, min_values=minimum, max_values=maximum)
    for number in range(options):
        select.add_option(f"Option {number}")
    sections = draft_sections(language, select, placement=None, library=library)
    return next(section for section in sections if section.name in ("Choices", "Auswahl")).lines[0]


@pytest.mark.parametrize(
    ("language", "minimum", "maximum", "expected"),
    [
        (LANGUAGE, 1, 1, "1 option"),
        (DE, 1, 1, "1 Option"),
        (LANGUAGE, 2, 2, "2 options"),
        (DE, 3, 3, "3 Optionen"),
        (LANGUAGE, 1, 3, "1 to 3"),
        (DE, 1, 3, "1 bis 3"),
        (LANGUAGE, 0, 1, "0 to 1"),
        (DE, 0, 5, "0 bis 5"),
    ],
)
def test_one_number_stands_alone_and_a_range_stays_a_range(
    language: SupportedLanguage, minimum: int, maximum: int, expected: str
) -> None:
    assert _choice(language, minimum, maximum) == expected


def test_the_choice_shows_what_was_set_even_when_there_are_fewer_options() -> None:
    assert _choice(LANGUAGE, 3, 3, options=0) == "3 options"  # nothing to choose from yet - the setting is still shown
    assert _choice(LANGUAGE, 3, 3, options=2) == "3 options"
    assert _choice(LANGUAGE, 1, 5, options=1) == "1 to 5"
    assert _choice(DE, 0, 3, options=0) == "0 bis 3"


def test_discord_is_still_told_no_more_than_the_dropdown_offers() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, min_values=0, max_values=3)

    assert select.selection_range() == (0, 1)  # no options yet: one at most
    assert select.selection_range(limit_to_options=False) == (0, 3)
    select.add_option("A")
    select.add_option("B")
    assert select.selection_range() == (0, 2) and select.selection_range(limit_to_options=False) == (0, 3)


def _choices_of(fields) -> str:  # type: ignore[no-untyped-def]
    """The text of the field about the choices, without the blank line that the row ends with."""
    value = next(field.value for field in fields if field.name.endswith("Choices"))
    return value.removesuffix(f"\n{BLANK_LINE}")


def test_the_limits_that_are_set_in_the_modal_are_what_the_screen_shows() -> None:
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, min_values=0, max_values=4)
    session.active_item_id = select.id

    fields = embed_views.InteractiveHubView(session).info_embed.fields

    assert _choices_of(fields) == "> 0 to 4"


def test_the_fields_of_a_new_dropdown_say_one_option() -> None:
    session = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")
    session.active_item_id = select.id

    fields = embed_views.InteractiveHubView(session).info_embed.fields

    assert _choices_of(fields) == "> 1 option"


# ------------------------------------------------------------------ the options screen


@pytest.fixture(params=["embed", "container"])
def builder(request: pytest.FixtureRequest):  # type: ignore[no-untyped-def]
    if request.param == "embed":
        session = BuilderSession(
            guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
        )
        return session, embed_views.OptionsView
    session = ContainerBuilderSession(  # type: ignore[assignment]
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    return session, container_views.OptionsView


def _dropdown(session, options: int = 0, mode: SelectMode = SelectMode.STRINGS) -> ItemDraft:  # type: ignore[no-untyped-def]
    select = session.library.new_draft(DraftKind.SELECT, mode=mode)
    for number in range(options):
        if mode is SelectMode.ROLES:
            select.add_option(f"Role {number}", role_id=100 + number)
        else:
            select.add_option(f"Option {number}")
    return select


def _labels(view: AnyView) -> list[str]:
    return [child.label or "" for child in view.walk_children() if isinstance(child, Button)]


def _text(view: AnyView) -> str:
    if hasattr(view, "info_embed"):
        embed = view.info_embed
        return f"{embed.title}\n{embed.description}"
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def test_no_button_of_the_screen_is_disabled(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    states = [
        (_dropdown(session, 0), None),
        (_dropdown(session, 1), None),
        (_dropdown(session, 3), None),
        (_dropdown(session, 3), 1),
        (_dropdown(session, 3), 2),
        (_dropdown(session, 25), 0),
        (_dropdown(session, 0, SelectMode.ROLES), None),
        (_dropdown(session, 2, SelectMode.ROLES), 1),
    ]

    for select, position in states:
        key = select.options[position].key if position is not None and select.options else None
        view = screen(session, select.id, active_key=key)

        disabled = [child.label for child in only(Button, view.walk_children()) if child.disabled]
        assert disabled == [], (select.mode, len(select.options), position)


def test_an_empty_dropdown_has_only_back_and_add_and_still_shows_its_dropdown(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 0)

    view = screen(session, select.id)

    assert _labels(view) == ["Back", "Create option"]
    (options,) = [child for child in view.walk_children() if isinstance(child, Select)]
    assert options.disabled  # empty, so there is nothing to pick - but it is there


def test_a_dropdown_with_one_option_has_nothing_to_move(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 1)

    assert _labels(screen(session, select.id)) == ["Back", "Create option", "Delete", "Look", "Actions", "Restrictions"]


@pytest.mark.parametrize(("position", "moves"), [(0, ["Down"]), (1, ["Up", "Down"]), (2, ["Up"])])
def test_an_option_can_only_move_where_there_is_room(builder, position: int, moves: list[str]) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 3)

    labels = _labels(screen(session, select.id, active_key=select.options[position].key))

    assert [label for label in labels if label in ("Up", "Down")] == moves


def test_the_options_of_a_role_dropdown_have_no_actions_and_no_restrictions(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 2, SelectMode.ROLES)

    labels = _labels(screen(session, select.id, active_key=select.options[0].key))

    assert labels == ["Back", "Create option", "Delete", "Look", "Down"]


def test_a_full_dropdown_cannot_add_more(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 25)

    labels = _labels(screen(session, select.id))

    assert "Create option" not in labels and "Delete" in labels


def test_no_row_is_left_empty(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    for select in (_dropdown(session, 0), _dropdown(session, 1), _dropdown(session, 0, SelectMode.ROLES)):
        view = screen(session, select.id)

        assert all(row.children for row in view.walk_children() if isinstance(row, ActionRow))
        view.to_components()  # nothing Discord would refuse


# ------------------------------------------------------------------ the title and the empty text


@pytest.mark.parametrize(("language", "title"), [(LANGUAGE, "🧩 ~ Options"), (DE, "🧩 ~ Optionen")])
def test_the_title_is_just_options(builder, language: SupportedLanguage, title: str) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    session.language = language
    named = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    unnamed = _dropdown(session, 0)

    for select in (named, unnamed):
        text = _text(screen(session, select.id))

        assert text.lstrip("#").lstrip().startswith(title)
        assert "Games" not in text and "Dropdown" not in text.split("\n")[0]


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_there_is_no_remark_that_there_are_no_options(builder, language: SupportedLanguage) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    session.language = language
    select = _dropdown(session, 0)

    lines = [line for line in _text(screen(session, select.id)).split("\n") if line.strip()]

    assert len(lines) == 2  # the title and what the screen is for - nothing about there being no options yet
    assert "builder." not in "\n".join(lines)


# ------------------------------------------------------------------ the list, the descriptions, the row of the look


def _neighbours(view: AnyView, label: str) -> list[str]:
    """The labels of the buttons in the row of the button with this label, in order."""
    button = find_button(view, label)
    parent = button.parent
    if isinstance(parent, ActionRow):  # the container builder
        return [child.label or "" for child in only(Button, parent.children)]
    row = button.row
    # the embed builder: the buttons in the same row
    return [child.label or "" for child in only(Button, view.children) if child.row == row]


@pytest.mark.parametrize(("language", "heading"), [(LANGUAGE, "**Added options:**"), (DE, "**Hinzugefügte Optionen:**")])
def test_the_added_options_are_listed_under_a_bold_heading(builder, language: SupportedLanguage, heading: str) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    session.language = language
    select = _dropdown(session, 2)

    lines = _text(screen(session, select.id)).split("\n")

    def listed(line: str) -> str:
        """A line of the list without the bullet that marks it."""
        return line.removeprefix(BULLET_ACTIVE).removeprefix(BULLET).strip()

    position = lines.index(heading)
    assert lines[position - 1] == ""  # a blank line above the heading
    assert [listed(line)[:2] for line in lines[position + 1 :]] == ["1.", "2."]


def test_there_is_no_heading_without_options(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 0)

    assert "Added options" not in _text(screen(session, select.id))


def test_the_dropdown_of_the_options_gives_every_option_the_description_that_was_set(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 0)
    select.add_option("Minecraft", description="Build and survive")
    select.add_option("Terraria")
    select.add_option("Long", description="x" * 100)

    view = screen(session, select.id, active_key=select.options[0].key)

    (switch,) = [child for child in view.walk_children() if isinstance(child, Select)]
    assert [option.description for option in switch.options] == ["Build and survive", None, "x" * 100]
    assert [option.default for option in switch.options] == [True, False, False]


def test_the_empty_dropdown_has_no_description_to_show(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 0)

    (switch,) = [child for child in screen(session, select.id).walk_children() if isinstance(child, Select)]

    assert [option.description for option in switch.options] == [None]


def test_the_look_sits_in_the_row_of_the_actions_and_the_restrictions(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 3)
    view = screen(session, select.id, active_key=select.options[1].key)

    assert _neighbours(view, "Look") == ["Look", "Actions", "Restrictions", "Up", "Down"]
    assert _neighbours(view, "Back") == ["Back", "Create option", "Delete"]


def test_the_look_of_an_option_of_a_role_dropdown_sits_with_the_moving_buttons(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 3, SelectMode.ROLES)
    view = screen(session, select.id, active_key=select.options[1].key)

    assert _neighbours(view, "Look") == ["Look", "Up", "Down"]


def test_the_look_of_a_single_option_has_a_row_of_its_own_with_the_actions(builder) -> None:  # type: ignore[no-untyped-def]
    session, screen = builder
    select = _dropdown(session, 1)

    assert _neighbours(screen(session, select.id), "Look") == ["Look", "Actions", "Restrictions"]


# ------------------------------------------------------------------ the titles of the actions and restrictions of an option


@pytest.fixture
def embed_and_container():
    embed = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    container = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )
    return (embed, embed_views), (container, container_views)


def _title(view: AnyView) -> str:
    """The title of a screen: the embed's, or the first heading of the container's text."""
    if hasattr(view, "info_embed"):
        return view.info_embed.title or ""
    text = next(child.content for child in view.walk_children() if isinstance(child, TextDisplay))
    return text.split("\n")[0].removeprefix("### ")


@pytest.mark.parametrize(
    ("language", "actions", "conditions"),
    [
        (LANGUAGE, "⚙️ ~ Actions of `Minecraft`", "🔒 ~ Restrictions of `Minecraft`"),
        (DE, "⚙️ ~ Aktionen von `Minecraft`", "🔒 ~ Bedingungen von `Minecraft`"),
    ],
)
def test_the_actions_and_restrictions_of_an_option_name_the_option(  # type: ignore[no-untyped-def]
    embed_and_container, language: SupportedLanguage, actions: str, conditions: str
) -> None:
    for session, views in embed_and_container:
        session.language = language
        select = _dropdown(session, 0)
        option = select.add_option("Minecraft")

        assert _title(views.ItemActionsView(session, select.id, option_key=option.key)) == actions
        assert _title(views.ItemConditionsView(session, select.id, option_key=option.key)) == conditions


def test_the_actions_and_restrictions_of_a_button_have_no_name_in_the_title(embed_and_container) -> None:  # type: ignore[no-untyped-def]
    for session, views in embed_and_container:
        button = session.library.new_draft(DraftKind.BUTTON, label="Gamer")

        assert _title(views.ItemActionsView(session, button.id)) == "⚙️ ~ Actions"
        assert _title(views.ItemConditionsView(session, button.id)) == "🔒 ~ Restrictions"


def test_a_backtick_in_the_name_of_an_option_does_not_end_the_code_span(embed_and_container) -> None:  # type: ignore[no-untyped-def]
    for session, views in embed_and_container:
        select = _dropdown(session, 0)
        option = select.add_option("It`s")

        assert _title(views.ItemActionsView(session, select.id, option_key=option.key)) == "⚙️ ~ Actions of `It's`"


async def test_the_options_screen_leads_to_titles_with_the_name(embed_and_container) -> None:  # type: ignore[no-untyped-def]
    for session, views in embed_and_container:
        select = _dropdown(session, 0)
        select.add_option("Minecraft")
        view = views.OptionsView(session, select.id)
        interaction = MagicMock()
        interaction.response.edit_message = AsyncMock()
        interaction.original_response = AsyncMock()
        button = find_button(view, "Actions")

        await button.callback(interaction)

        shown = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
        assert isinstance(shown, views.ItemActionsView) and _title(shown) == "⚙️ ~ Actions of `Minecraft`"

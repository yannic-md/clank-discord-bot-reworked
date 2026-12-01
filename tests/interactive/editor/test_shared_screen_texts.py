import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from discord.ui import Button, Select, TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item as container_place
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item as embed_place
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.describe import BLANK_LINE
from features.misc.builder.interactive.messages import screen
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    Question,
    SelectMode,
)

LOCALES = Path(__file__).resolve().parents[3] / "locales"

# What the two builders used to keep twice, and now share.
MOVED_BUTTONS = {
    "actions",
    "conditions",
    "form_title",
    "look",
    "option_add",
    "options",
    "place",
    "question_add",
    "questions",
}
MOVED_INFO = {"actions", "conditions", "options", "questions", "webhook_confirm"}
MOVED_PLACEHOLDERS = {
    "switch_action",
    "no_actions",
    "add_action",
    "add_action_full",
    "switch_condition",
    "no_conditions",
    "add_condition",
    "add_condition_full",
    "add_condition_limit",
    "switch_option",
    "no_options",
    "switch_question",
    "no_questions",
    "placement_target",
    "placement_empty",
}


def _locale(language: SupportedLanguage, domain: str) -> dict:
    return json.loads((LOCALES / language.value / "builder" / f"{domain}.json").read_text(encoding="utf8"))


def _pair(language: SupportedLanguage) -> tuple[BuilderSession, ContainerBuilderSession]:
    """An embed and a container session holding the same items: a button with an action and a restriction, a
    dropdown with an option, and a form with a question."""
    embed = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=language
    )
    container = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=language
    )
    for session in (embed, container):
        button = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
        button.config.actions.append(Action(ActionType.ROLE_ADD, roles=(3,)))
        button.config.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(4,)))
        pick = session.library.new_draft(DraftKind.SELECT, placeholder="Pick")
        pick.add_option("Red")
        session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?")])
    return embed, container


def _draft(session: BuilderSession | ContainerBuilderSession, kind: DraftKind) -> ItemDraft:
    return next(draft for draft in session.library.items.values() if draft.kind is kind)


def _container_text(view: Any) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


def _embed_text(view: Any) -> str:
    embed = view.embeds[0]
    return f"### {embed.title}\n{embed.description}"


def _controls(view: Any, kind: type) -> list[Any]:
    return [child for child in view.walk_children() if isinstance(child, kind)]


def _labels(view: Any) -> list[str]:
    """The labels of the buttons and the placeholders of the dropdowns of a screen, in order."""
    return [
        (child.label or "") if isinstance(child, Button) else (child.placeholder or "")
        for child in view.walk_children()
        if isinstance(child, Button | Select)
    ]


def _screens(embed: BuilderSession, container: ContainerBuilderSession) -> dict[str, tuple[Any, Any]]:
    """The same screen of each builder, for every screen that has texts of its own."""
    views: dict[str, tuple[Any, Any]] = {}
    sessions = (embed, container)
    modules = (embed_views, container_views)

    def both(name: str, build) -> None:  # type: ignore[no-untyped-def]
        views[name] = tuple(build(module, session) for module, session in zip(modules, sessions, strict=True))

    both("actions", lambda m, s: m.ItemActionsView(s, _draft(s, DraftKind.BUTTON).id))
    both("conditions", lambda m, s: m.ItemConditionsView(s, _draft(s, DraftKind.BUTTON).id))
    both("options", lambda m, s: m.OptionsView(s, _draft(s, DraftKind.SELECT).id))
    both("questions", lambda m, s: m.QuestionsView(s, _draft(s, DraftKind.FORM).id))
    both("form", lambda m, s: m.FormView(s, _draft(s, DraftKind.FORM).id))
    both("hub", lambda m, s: m.InteractiveHubView(_selected(s)))
    both("hub_select", lambda m, s: m.InteractiveHubView(_selected(s, DraftKind.SELECT)))
    return views


def _selected(session, kind: DraftKind = DraftKind.BUTTON):  # type: ignore[no-untyped-def]
    session.active_item_id = _draft(session, kind).id
    return session


# ------------------------------------------------------------------ where the texts live


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_builders_no_longer_keep_a_copy_of_the_shared_texts(language: SupportedLanguage) -> None:
    for domain in ("embed", "container"):
        data = _locale(language, domain)
        assert not MOVED_INFO & set(data["info"]), domain
        assert not MOVED_PLACEHOLDERS & set(data["placeholders"]), domain
        assert not MOVED_BUTTONS & set(data["buttons"]), domain
        placement = data["info"]["placement"]
        assert not {"title", "description", "confirm", "list", "truncated"} & set(placement), domain
        assert placement["rows"].strip()  # what is left of the placement texts is what differs between the builders


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_shared_locale_has_every_text(language: SupportedLanguage) -> None:
    screens = _locale(language, "interactive")["screens"]

    assert MOVED_BUTTONS | {"edit", "delete"} == set(screens["buttons"])
    assert set(screens["placeholders"]) == MOVED_PLACEHOLDERS
    assert MOVED_INFO | {"placement", "buttons", "placeholders"} == set(screens)
    assert set(screens["placement"]) == {"title", "description", "confirm", "list", "truncated"}


def test_the_german_texts_are_the_reworded_ones() -> None:
    texts = _locale(SupportedLanguage.GERMAN, "interactive")["screens"]

    assert "wie sie im unteren Dropdown-Menü dargestellt sind" in texts["actions"]["description"]
    assert texts["placeholders"]["add_condition"] == "Füge eine Bedingung hinzu.. ➕"
    assert texts["placeholders"]["placement_target"] == "Wähle eine Platzierung aus.. 📍"


def test_screen_translates_a_shared_text_with_its_variables() -> None:
    assert screen(SupportedLanguage.ENGLISH, "placement.title", name="`X`") == "📍 ~ Place element `X`"
    assert screen(SupportedLanguage.ENGLISH, "buttons.questions") == "Questions"
    assert screen(SupportedLanguage.GERMAN, "placement.truncated", shown=3, total=5) == (
        "› Hier werden nur die ersten 3 von 5 Reihen angezeigt."
    )


# ------------------------------------------------------------------ both builders show the same


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("name", ["actions", "conditions", "options", "questions", "form"])
def test_both_builders_say_the_same_on_a_screen(language: SupportedLanguage, name: str) -> None:
    embed, container = _pair(language)
    embed_view, container_view = _screens(embed, container)[name]

    # every line the embed screen shows - its heading, its info text, the list under it - is on the container screen
    # as well (the embed screen has blank lines of its own to space its fields)
    shown = _container_text(container_view).split("\n")
    for line in _embed_text(embed_view).split("\n"):
        if line.strip() and line != BLANK_LINE and not line.startswith(("`", "> ")):
            assert line in shown, line
    assert "builder." not in "\n".join(shown)


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("name", ["actions", "conditions", "options", "questions", "form", "hub", "hub_select"])
def test_both_builders_label_the_controls_of_a_screen_alike(language: SupportedLanguage, name: str) -> None:
    embed, container = _pair(language)
    embed_view, container_view = _screens(embed, container)[name]

    assert sorted(_labels(embed_view)) == sorted(_labels(container_view))
    assert not any("builder." in label for label in _labels(container_view))


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_screens_that_ask_for_a_new_item_use_the_same_dropdown_texts(language: SupportedLanguage) -> None:
    embed, container = _pair(language)
    for session in (embed, container):
        for draft in session.library.items.values():
            if draft.kind is DraftKind.FORM:
                continue
            draft.config.actions.clear()
            draft.config.conditions.clear()

    embed_view, container_view = _screens(embed, container)["actions"]

    assert [select.placeholder for select in _controls(embed_view, Select)] == [
        select.placeholder for select in _controls(container_view, Select)
    ]
    assert _controls(container_view, Select)[0].placeholder == screen(language, "placeholders.no_actions")


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_a_dropdown_of_roles_is_described_by_the_shared_text_in_both_builders(language: SupportedLanguage) -> None:
    embed, container = _pair(language)
    for session in (embed, container):
        roles = session.library.new_draft(DraftKind.SELECT, placeholder="Roles", mode=SelectMode.ROLES)
        roles.add_option("Gamer")

    text = screen(language, "options.description.roles")
    assert text in _embed_text(embed_views.OptionsView(embed, roles_id(embed)))
    assert text in _container_text(container_views.OptionsView(container, roles_id(container)))


def roles_id(session: BuilderSession | ContainerBuilderSession) -> int:
    return next(draft.id for draft in session.library.items.values() if draft.mode is SelectMode.ROLES)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_placement_screens_share_their_title_and_their_explanation(language: SupportedLanguage) -> None:
    embed, container = _pair(language)
    for session, place in ((embed, embed_place), (container, container_place)):
        other = session.library.new_draft(DraftKind.BUTTON, label="Other")
        assert place(session, other, "new_row" if session is embed else "new_row:root") is None  # type: ignore[arg-type]  # something is placed
    embed_view = embed_views.PlacementView(embed, _draft(embed, DraftKind.BUTTON).id)
    container_view = container_views.PlacementView(container, _draft(container, DraftKind.BUTTON).id)

    embed_text, container_text = _embed_text(embed_view), _container_text(container_view)

    assert embed_text.split("\n")[0] == container_text.split("\n")[0]  # the title
    intro = screen(language, "placement.description")
    assert intro in embed_text and intro in container_text
    rows = {
        "embed": _locale(language, "embed")["info"]["placement"]["rows"],
        "container": _locale(language, "container")["info"]["placement"]["rows"],
    }
    assert rows["embed"] in embed_text and rows["container"] in container_text
    assert rows["embed"] != rows["container"]  # where a button may go is what the builders do not share

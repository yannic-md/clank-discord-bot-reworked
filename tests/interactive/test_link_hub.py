from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import ActionRow, Button

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.editor.modals import ButtonModal
from features.misc.builder.interactive.editor.overview import delete_label
from features.misc.builder.interactive.models import SelectMode
from tests.interactive.screen_support import AnyView, only

LANGUAGE = SupportedLanguage.ENGLISH


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


@pytest.fixture(params=["embed", "container"])
def builder(
    request: pytest.FixtureRequest,
) -> tuple[BuilderSession | ContainerBuilderSession, Callable[..., AnyView]]:
    if request.param == "embed":
        return _embed_session(), embed_views.InteractiveHubView
    return _container_session(), container_views.InteractiveHubView


def _open(builder, draft: ItemDraft) -> AnyView:  # type: ignore[no-untyped-def]
    session, hub = builder
    session.active_item_id = draft.id
    return hub(session)


def _button(view: AnyView, label: str) -> Button | None:
    for child in view.walk_children():
        if isinstance(child, Button) and child.label == label and child.url is None:
            return child
    return None


def _neighbours(view: AnyView, label: str) -> list[str]:
    """The labels of the buttons in the row of the button with this label, in order."""
    button = _button(view, label)
    assert button is not None, label
    parent = button.parent
    if isinstance(parent, ActionRow):  # the container builder
        return [child.label or "" for child in only(Button, parent.children)]
    row = button.row
    # the embed builder: the buttons that share the row
    return [child.label or "" for child in only(Button, view.children) if child.row == row and child.url is None]


def test_a_link_button_has_neither_actions_nor_conditions(builder) -> None:  # type: ignore[no-untyped-def]
    link = builder[0].library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _open(builder, link)

    assert _button(view, "Actions") is None and _button(view, "Restrictions") is None


def test_the_look_of_a_link_button_sits_next_to_delete_in_the_first_row(builder) -> None:  # type: ignore[no-untyped-def]
    link = builder[0].library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _open(builder, link)

    assert _neighbours(view, "Look") == ["Back", "Look", delete_label(LANGUAGE, link)]  # left of "Delete"


def test_the_first_row_still_has_room_for_moving_the_link_button(builder) -> None:  # type: ignore[no-untyped-def]
    session = builder[0]
    session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _open(builder, link)

    assert _neighbours(view, "Look") == ["Back", "Look", delete_label(LANGUAGE, link), "Up", "Down"]


def test_a_link_button_leaves_no_row_empty(builder) -> None:  # type: ignore[no-untyped-def]
    link = builder[0].library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")

    view = _open(builder, link)

    if isinstance(builder[0], BuilderSession):
        assert not [c for c in view.children if getattr(c, "row", None) == 1]  # nothing is left in the second row
    rows = [child for child in view.walk_children() if isinstance(child, ActionRow)]
    assert all(row.children for row in rows)  # the container builder must not send an empty row
    view.to_components()


def test_a_button_that_runs_actions_keeps_its_settings_in_a_second_row(builder) -> None:  # type: ignore[no-untyped-def]
    button = builder[0].library.new_draft(DraftKind.BUTTON, label="Gamer")

    view = _open(builder, button)

    assert _neighbours(view, "Look") == ["Look", "Actions", "Restrictions"]
    assert _neighbours(view, "Back") == ["Back", delete_label(LANGUAGE, button)]
    for label in ("Look", "Actions", "Restrictions"):
        assert _button(view, label) is not None and not _button(view, label).disabled  # type: ignore[union-attr]


@pytest.mark.parametrize("mode", list(SelectMode))
def test_a_dropdown_keeps_its_settings_in_a_second_row(builder, mode: SelectMode) -> None:  # type: ignore[no-untyped-def]
    select = builder[0].library.new_draft(DraftKind.SELECT, mode=mode, placeholder="Pick")

    view = _open(builder, select)

    assert _neighbours(view, "Look") == ["Look", "Options", "Restrictions"]


async def test_the_look_button_in_the_first_row_opens_the_link_modal(builder) -> None:  # type: ignore[no-untyped-def]
    link = builder[0].library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    view = _open(builder, link)
    interaction = MagicMock()
    interaction.response.send_modal = AsyncMock()

    look = _button(view, "Look")
    assert look is not None
    await look.callback(interaction)

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ButtonModal) and modal.draft is link


def test_the_german_screen_names_the_look_in_the_first_row() -> None:
    session = _embed_session()
    session.language = SupportedLanguage.GERMAN
    link = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    session.active_item_id = link.id

    view = embed_views.InteractiveHubView(session)

    labels = [c.label for c in only(Button, view.children) if c.row == 0]
    assert labels == ["Zurück", "Aussehen", delete_label(SupportedLanguage.GERMAN, link)]

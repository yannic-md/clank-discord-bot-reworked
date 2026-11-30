from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import Select

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import MAX_ITEMS_PER_MESSAGE, DraftKind, InteractiveLibrary
from features.misc.builder.interactive.editor.modals import SelectLookModal
from features.misc.builder.interactive.editor.overview import KIND_ROLES, KIND_TEXTS, start_element
from features.misc.builder.interactive.models import SelectMode
from tests.interactive.screen_support import input_label, set_values

LANGUAGE = SupportedLanguage.ENGLISH


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def _filled(modal: SelectLookModal, placeholder: str = "", minimum: str = "1", maximum: str = "1") -> SelectLookModal:
    """The modal as if the user had typed these values."""
    modal.placeholder_input = SimpleNamespace(value=placeholder)  # type: ignore[assignment]
    modal.min_input = SimpleNamespace(value=minimum)  # type: ignore[assignment]
    modal.max_input = SimpleNamespace(value=maximum)  # type: ignore[assignment]
    return modal


async def _modal_for(kind: str, library: InteractiveLibrary, after: AsyncMock) -> SelectLookModal:
    interaction = _interaction()
    await start_element(interaction, LANGUAGE, library, kind, after)
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, SelectLookModal)
    return modal


# ------------------------------------------------------------------ the modal that creates


@pytest.mark.parametrize(("kind", "mode"), [(KIND_TEXTS, SelectMode.STRINGS), (KIND_ROLES, SelectMode.ROLES)])
async def test_choosing_a_dropdown_kind_opens_the_look_modal_and_creates_nothing_yet(kind: str, mode: SelectMode) -> None:
    library = InteractiveLibrary()

    modal = await _modal_for(kind, library, AsyncMock())

    assert modal.draft is None and modal.mode is mode and modal.library is library
    assert library.items == {}


def test_the_modal_for_a_new_dropdown_starts_with_the_usual_defaults() -> None:
    modal = SelectLookModal(LANGUAGE, None, AsyncMock(), library=InteractiveLibrary())

    assert modal.placeholder_input.default is None
    assert (modal.min_input.default, modal.max_input.default) == ("1", "1")


async def test_submitting_creates_the_dropdown_with_what_was_typed() -> None:
    library = InteractiveLibrary()
    after = AsyncMock()
    modal = _filled(await _modal_for(KIND_ROLES, library, after), "  Pick your games  ", "0", "3")

    await modal.on_submit(_interaction())

    (created,) = library.items.values()
    assert created.kind is DraftKind.SELECT and created.mode is SelectMode.ROLES
    assert created.placeholder == "Pick your games" and (created.min_values, created.max_values) == (0, 3)
    assert after.await_args_list[-1].args[1:] == (created.id, None)


async def test_an_empty_placeholder_is_none() -> None:
    library = InteractiveLibrary()
    modal = _filled(await _modal_for(KIND_TEXTS, library, AsyncMock()), "   ")

    await modal.on_submit(_interaction())

    (created,) = library.items.values()
    assert created.placeholder is None and created.mode is SelectMode.STRINGS


@pytest.mark.parametrize(("minimum", "maximum"), [("abc", "1"), ("2", "1"), ("0", "0"), ("1", "26"), ("-1", "2"), ("", "")])
async def test_limits_that_do_not_work_create_nothing_and_say_why(minimum: str, maximum: str) -> None:
    library = InteractiveLibrary()
    after = AsyncMock()
    modal = _filled(await _modal_for(KIND_TEXTS, library, after), "x", minimum, maximum)

    await modal.on_submit(_interaction())

    assert library.items == {}
    assert after.await_args_list[-1].args[1] is None and "Invalid Range" in after.await_args_list[-1].args[2]


async def test_a_full_library_creates_nothing_either() -> None:
    library = InteractiveLibrary()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        library.new_draft(DraftKind.BUTTON, label=str(number))
    after = AsyncMock()
    modal = _filled(await _modal_for(KIND_TEXTS, library, after), "x")

    await modal.on_submit(_interaction())

    assert len(library.items) == MAX_ITEMS_PER_MESSAGE
    assert after.await_args_list[-1].args[1] is None and "Limit Reached" in after.await_args_list[-1].args[2]


async def test_changing_an_existing_dropdown_still_changes_it_in_place() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Old")
    after = AsyncMock()
    modal = SelectLookModal(LANGUAGE, select, after)
    assert modal.placeholder_input.default == "Old"
    _filled(modal, "New", "1", "2")

    await modal.on_submit(_interaction())

    assert library.items == {select.id: select} and select.placeholder == "New" and select.max_values == 2
    assert after.await_args_list[-1].args[1:] == (select.id, None)


async def test_an_invalid_change_keeps_the_dropdown_and_its_id() -> None:
    library = InteractiveLibrary()
    select = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Old")
    after = AsyncMock()
    modal = _filled(SelectLookModal(LANGUAGE, select, after), "New", "5", "2")

    await modal.on_submit(_interaction())

    assert select.placeholder == "Old" and after.await_args_list[-1].args[1] == select.id


def test_a_modal_that_creates_has_nowhere_to_create_without_a_library() -> None:
    with pytest.raises(AssertionError):
        SelectLookModal(LANGUAGE, None, AsyncMock())


# ------------------------------------------------------------------ the screens of both builders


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


async def _kind_modal(session, views, kind: str) -> SelectLookModal:  # type: ignore[no-untyped-def]
    view = views.ElementKindView(session)
    (kinds,) = [child for child in view.walk_children() if isinstance(child, Select)]
    interaction = _interaction()
    set_values(kinds, kind)
    await kinds.callback(interaction)
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, SelectLookModal)
    return modal


async def test_the_screen_opens_the_modal_and_shows_the_new_dropdown_once_it_is_submitted(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    modal = _filled(await _kind_modal(session, views, KIND_ROLES), "Roles", "0", "2")
    assert session.library.items == {} and session.active_item_id is None

    interaction = _interaction()
    await modal.on_submit(interaction)

    (created,) = session.library.items.values()
    assert created.mode is SelectMode.ROLES and session.active_item_id == created.id
    shown = interaction.response.edit_message.await_args_list[-1].kwargs["view"]
    assert isinstance(shown, views.InteractiveHubView)


async def test_the_screen_shows_the_kinds_again_with_the_reason_when_the_modal_is_refused(builder) -> None:  # type: ignore[no-untyped-def]
    session, views = builder
    modal = _filled(await _kind_modal(session, views, KIND_TEXTS), "x", "4", "2")

    interaction = _interaction()
    await modal.on_submit(interaction)

    assert session.library.items == {} and session.active_item_id is None
    assert isinstance(interaction.response.edit_message.await_args_list[-1].kwargs["view"], views.ElementKindView)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_modal_for_a_new_dropdown_fits_discords_limits(language: SupportedLanguage) -> None:
    modal = SelectLookModal(language, None, AsyncMock(), library=InteractiveLibrary())

    assert 0 < len(modal.title) <= 45
    for child in modal.children:
        assert 0 < len(input_label(child) or "") <= 45
        assert child.placeholder is None or len(child.placeholder) <= 100  # type: ignore[attr-defined]
    assert len(modal.to_components()) == 3  # the placeholder and the two limits

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui import Button, Select, TextDisplay

from core.enums.language import SupportedLanguage
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item as place_in_container
from features.misc.builder.container.views import gui as container_gui
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item as place_in_embed
from features.misc.builder.embed.views import gui as embed_gui
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import (
    MAX_ITEMS_PER_MESSAGE,
    DraftKind,
    InteractiveLibrary,
    ItemDraft,
)
from features.misc.builder.interactive.editor.describe import BLANK_LINE, draft_name, is_custom_emoji
from features.misc.builder.interactive.editor.modals import ButtonModal, SelectLookModal
from features.misc.builder.interactive.editor.overview import (
    KIND_BUTTON,
    KIND_LINK,
    KIND_ROLES,
    KIND_TEXTS,
    element_after,
    element_kinds,
    element_options,
    hub_text,
    item_description,
    kind_options,
    kind_view_text,
    overview_text,
)
from features.misc.builder.interactive.models import Action, ActionType, Condition, ConditionType, Question, SelectMode
from features.misc.builder.session import WebhookSender
from tests.interactive.screen_support import AnyView, find_button, set_values
from tests.shared_support import reread

LANGUAGE = SupportedLanguage.ENGLISH


# ------------------------------------------------------------------ the shared pieces


def _library() -> InteractiveLibrary:
    library = InteractiveLibrary()
    library.new_draft(DraftKind.BUTTON, label="Gamer")
    library.new_draft(DraftKind.FORM, label="Application", questions=[Question("Name?")])
    library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    library.new_draft(DraftKind.FORM, label="Report", questions=[Question("What?"), Question("Where?")])
    library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES)
    return library


def test_clickable_elements_and_forms_keep_their_own_order() -> None:
    library = _library()

    assert [draft.label for draft in library.elements()] == ["Gamer", "Docs", None]
    assert [draft.label for draft in library.forms()] == ["Application", "Report"]

    docs = next(draft for draft in library.elements() if draft.label == "Docs")
    assert library.move(docs.id, -1) is True
    assert [draft.label for draft in library.elements()] == ["Docs", "Gamer", None]
    assert [draft.label for draft in library.forms()] == ["Application", "Report"]  # untouched


def test_an_item_cannot_move_past_the_ends_or_when_it_is_unknown() -> None:
    library = _library()
    first, last = library.elements()[0], library.elements()[-1]

    assert library.move(first.id, -1) is False
    assert library.move(last.id, 1) is False
    assert library.move(999, 1) is False
    assert [draft.id for draft in library.elements()][0] == first.id

    only = InteractiveLibrary()
    single = only.new_draft(DraftKind.BUTTON, label="x")
    assert only.move(single.id, 1) is False and only.move(single.id, -1) is False


def test_the_dropdown_lists_the_elements_only_and_marks_the_active_one() -> None:
    library = _library()
    gamer, docs, select = library.elements()

    options = element_options(LANGUAGE, library, active_id=gamer.id, is_placed=lambda item_id: item_id == gamer.id)

    assert [option.value for option in options] == [str(docs.id), str(select.id), str(gamer.id)]  # placed ones last
    assert [option.default for option in options] == [False, False, True]
    assert [option.description for option in options] == ["Not placed yet.", "Not placed yet.", "Placed in the message."]


def test_a_full_message_lists_every_element_in_the_dropdown() -> None:
    library = InteractiveLibrary()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        library.new_draft(DraftKind.BUTTON, label=str(number))

    options = element_options(LANGUAGE, library, active_id=None, is_placed=lambda _item_id: False)

    assert len(options) == MAX_ITEMS_PER_MESSAGE  # Discord allows 25 entries in a dropdown


def test_only_link_buttons_are_on_offer_while_a_custom_sender_is_set() -> None:
    kinds = [KIND_BUTTON, KIND_LINK, KIND_TEXTS, KIND_ROLES]

    assert element_kinds(webhook=True) == [KIND_LINK]
    assert element_kinds(webhook=False) == kinds
    assert [option.value for option in kind_options(LANGUAGE, element_kinds(webhook=False))] == kinds


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_overview_explains_elements_and_actions_and_the_custom_sender(language: SupportedLanguage) -> None:
    plain = overview_text(language, webhook=False)
    with_sender = overview_text(language, webhook=True)

    assert plain.count("›") == 2 and "**" in plain
    assert with_sender.startswith(plain) and len(with_sender) > len(plain)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_custom_sender_note_is_one_blank_line_below_the_text(language: SupportedLanguage) -> None:
    plain = overview_text(language, webhook=False)

    assert overview_text(language, webhook=True) == f"{plain}\n\n{hub_text(language, 'webhook_note')}"
    assert "\n\n\n" not in overview_text(language, webhook=True)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_screen_that_asks_for_the_kind_names_the_custom_sender_rule(language: SupportedLanguage) -> None:
    plain = kind_view_text(language, webhook=False)
    with_sender = kind_view_text(language, webhook=True)

    assert with_sender.startswith(plain) and len(with_sender) > len(plain)
    assert with_sender.split("\n\n")[-1] == overview_text(language, webhook=True).split("\n\n")[-1]


# ------------------------------------------------------------------ the screens of both builders


@dataclass
class Adapter:
    """What differs between the two builders' screens, so the same tests can run against both."""

    name: str
    session: Callable[[], BuilderSession | ContainerBuilderSession]
    hub: Callable[..., AnyView]
    kind_view: Callable[..., AnyView]
    hub_class: type
    kind_class: type
    text: Callable[[AnyView], str]


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=LANGUAGE,
    )


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=LANGUAGE,
    )


def _embed_text(view: Any) -> str:
    embed = view.info_embed
    return f"{embed.title or ''}\n{embed.description or ''}"


def _container_text(view: AnyView) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


ADAPTERS = [
    Adapter(
        "embed",
        _embed_session,
        embed_views.InteractiveHubView,
        embed_views.ElementKindView,
        embed_views.InteractiveHubView,
        embed_views.ElementKindView,
        _embed_text,
    ),
    Adapter(
        "container",
        _container_session,
        container_views.InteractiveHubView,
        container_views.ElementKindView,
        container_views.InteractiveHubView,
        container_views.ElementKindView,
        _container_text,
    ),
]


@pytest.fixture(params=ADAPTERS, ids=lambda adapter: adapter.name)
def adapter(request: pytest.FixtureRequest) -> Adapter:
    return request.param


def _fill(session: BuilderSession | ContainerBuilderSession) -> tuple[ItemDraft, ItemDraft, ItemDraft]:
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮")
    docs = session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    form = session.library.new_draft(DraftKind.FORM, label="Application", questions=[Question("Name?")])
    gamer.config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))
    return gamer, docs, form


def _buttons(view: AnyView) -> list[Button]:
    return [child for child in view.walk_children() if isinstance(child, Button)]


def _label(view: AnyView, text: str) -> Button | None:
    return next((button for button in _buttons(view) if button.label == text), None)


def _select_offering(view: AnyView, entry: str) -> Select:
    """The dropdown of the screen that has an option with this value."""
    for child in view.walk_children():
        if isinstance(child, Select) and any(option.value == entry for option in child.options):
            return child
    raise LookupError(f"no dropdown offers {entry!r}")


def _selects(view: AnyView) -> list[Select]:
    return [child for child in view.walk_children() if isinstance(child, Select)]


def _interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.original_response = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


async def _choose(select: Select, value: str) -> MagicMock:
    interaction = _interaction()
    set_values(select, value)
    await select.callback(interaction)
    return interaction


def _shown(interaction: MagicMock) -> AnyView:
    return interaction.response.edit_message.await_args_list[-1].kwargs["view"]


def test_the_hub_opens_on_its_overview_even_when_elements_exist(adapter: Adapter) -> None:
    session = adapter.session()
    _fill(session)

    view = adapter.hub(session)

    text = adapter.text(view)
    assert "Buttons & Dropdowns" in text and "Clickable elements" in text and "actions" in text
    assert "Gamer" not in text and "Application" not in text
    assert session.active_item_id is None
    assert _label(view, "Back") is not None and _label(view, "Add element") is not None
    assert _label(view, "Delete button") is None and _label(view, "Delete dropdown") is None  # nothing selected
    assert _label(view, "Look") is None and _label(view, "Conditions") is None  # nothing to edit yet


def test_the_overview_has_no_text_about_missing_buttons(adapter: Adapter) -> None:
    session = adapter.session()

    text = adapter.text(adapter.hub(session))

    assert "No buttons yet" not in text and "no buttons" not in text.lower()


def test_without_elements_there_is_no_dropdown_and_no_delete_button_but_a_create_button(adapter: Adapter) -> None:
    session = adapter.session()

    view = adapter.hub(session)

    assert _selects(view) == []
    assert _label(view, "Delete button") is None
    create = _label(view, "Add element")
    assert create is not None and create.disabled is False
    assert _label(view, "Back") is not None


def test_with_elements_there_is_a_dropdown_without_a_create_entry_and_the_create_button_stays(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, form = _fill(session)

    view = adapter.hub(session)

    (dropdown,) = _selects(view)
    assert [option.value for option in dropdown.options] == [str(gamer.id), str(docs.id)]  # no create entry, no form
    assert not any(option.default for option in dropdown.options)
    assert _label(view, "Add element") is not None
    assert str(form.id) not in [option.value for option in dropdown.options]


def test_there_is_no_dropdown_of_actions_any_more(adapter: Adapter) -> None:
    session = adapter.session()
    _fill(session)

    view = adapter.hub(session)

    assert len(_selects(view)) == 1
    assert not any("action" in (select.placeholder or "").lower() for select in _selects(view))


def test_the_create_button_is_disabled_while_the_message_is_full(adapter: Adapter) -> None:
    session = adapter.session()
    for number in range(MAX_ITEMS_PER_MESSAGE):
        session.library.new_draft(DraftKind.BUTTON, label=str(number))

    assert find_button(adapter.hub(session), "Add element").disabled is True


def test_a_selected_element_shows_only_itself_and_is_explained(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id

    view = adapter.hub(session)

    text = adapter.text(view)
    assert "Edit button" in text and "manage the button" in text and "Gamer" in text
    assert "Clickable elements" not in text  # the overview is not shown next to it
    (dropdown,) = _selects(view)
    assert [option.value for option in dropdown.options if option.default] == [str(gamer.id)]
    assert _label(view, "Look") is not None and _label(view, "Place") is not None
    assert _label(view, "Delete button") is not None and _label(view, "Delete dropdown") is None
    assert _label(view, "Add element") is None  # adding is done from the overview


def test_a_form_is_never_selected_in_the_hub(adapter: Adapter) -> None:
    session = adapter.session()
    _gamer, _docs, form = _fill(session)
    session.active_item_id = form.id

    text = adapter.text(adapter.hub(session))

    assert "Clickable elements" in text and session.active_item_id is None


def test_an_element_that_no_longer_exists_falls_back_to_the_overview(adapter: Adapter) -> None:
    session = adapter.session()
    session.active_item_id = 4711

    text = adapter.text(adapter.hub(session))

    assert "Clickable elements" in text and session.active_item_id is None


def test_the_order_buttons_only_appear_when_there_are_several_elements(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, _form = _fill(session)

    session.active_item_id = gamer.id
    view = adapter.hub(session)
    assert find_button(view, "Up").disabled is True and find_button(view, "Down").disabled is False

    session.active_item_id = docs.id
    view = adapter.hub(session)
    assert find_button(view, "Up").disabled is False and find_button(view, "Down").disabled is True

    session.library.remove(docs.id)
    session.active_item_id = gamer.id
    view = adapter.hub(session)
    assert _label(view, "Up") is None and _label(view, "Down") is None


async def test_the_order_buttons_move_the_element_in_its_list(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, _form = _fill(session)
    session.active_item_id = gamer.id
    view = adapter.hub(session)
    interaction = _interaction()

    await find_button(view, "Down").callback(interaction)

    assert [draft.id for draft in session.library.elements()] == [docs.id, gamer.id]
    assert isinstance(_shown(interaction), adapter.hub_class)
    assert session.active_item_id == gamer.id


async def test_picking_an_element_selects_it(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    (dropdown,) = _selects(adapter.hub(session))

    interaction = await _choose(dropdown, str(gamer.id))

    assert session.active_item_id == gamer.id and isinstance(_shown(interaction), adapter.hub_class)


async def test_the_create_button_asks_for_the_kind(adapter: Adapter) -> None:
    session = adapter.session()
    interaction = _interaction()

    await find_button(adapter.hub(session), "Add element").callback(interaction)

    assert isinstance(_shown(interaction), adapter.kind_class)
    interaction.response.send_modal.assert_not_awaited()


async def test_a_custom_sender_still_goes_through_the_kind_screen_which_says_why(adapter: Adapter) -> None:
    session = adapter.session()
    session.webhook = WebhookSender(username="Clank")
    interaction = _interaction()

    await find_button(adapter.hub(session), "Add element").callback(interaction)

    kind_view = _shown(interaction)
    assert isinstance(kind_view, adapter.kind_class)
    assert "Custom sender active" in adapter.text(kind_view)
    (kinds,) = _selects(kind_view)
    assert [option.value for option in kinds.options] == [KIND_LINK]


def test_the_kind_screen_names_no_custom_sender_when_there_is_none(adapter: Adapter) -> None:
    session = adapter.session()

    view = adapter.kind_view(session)

    assert "Custom sender" not in adapter.text(view)
    (kinds,) = _selects(view)
    assert [option.value for option in kinds.options] == [KIND_BUTTON, KIND_LINK, KIND_TEXTS, KIND_ROLES]


async def test_the_kind_screen_opens_the_look_modal_of_what_was_chosen(adapter: Adapter) -> None:
    session = adapter.session()
    view = adapter.kind_view(session)
    (kinds,) = _selects(view)

    modal_interaction = await _choose(kinds, KIND_BUTTON)
    modal = modal_interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, ButtonModal) and modal.kind is DraftKind.BUTTON

    for kind, mode in ((KIND_TEXTS, SelectMode.STRINGS), (KIND_ROLES, SelectMode.ROLES)):
        dropdown_interaction = await _choose(kinds, kind)
        dropdown_modal = dropdown_interaction.response.send_modal.await_args_list[-1].args[0]
        assert isinstance(dropdown_modal, SelectLookModal) and dropdown_modal.mode is mode
        assert dropdown_modal.draft is None  # a new dropdown, made once the modal is submitted

    assert session.library.items == {} and session.active_item_id is None  # closing the modals creates nothing


async def test_the_kind_screen_goes_back_to_the_overview(adapter: Adapter) -> None:
    session = adapter.session()
    interaction = _interaction()

    await find_button(adapter.kind_view(session), "Back").callback(interaction)

    assert isinstance(_shown(interaction), adapter.hub_class)


async def test_deleting_the_selected_element_selects_the_next_one(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, form = _fill(session)
    session.active_item_id = gamer.id
    interaction = _interaction()

    await find_button(adapter.hub(session), "Delete button").callback(interaction)

    assert session.library.get(gamer.id) is None and session.active_item_id == docs.id
    assert session.library.get(form.id) is None  # the form belonged to the element's action
    shown = _shown(interaction)
    assert isinstance(shown, adapter.hub_class) and "Edit button" in adapter.text(shown)  # not the overview


async def test_deleting_the_only_element_goes_back_to_the_overview(adapter: Adapter) -> None:
    session = adapter.session()
    only = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    session.active_item_id = only.id
    interaction = _interaction()

    await find_button(adapter.hub(session), "Delete button").callback(interaction)

    assert session.library.elements() == [] and reread(session.active_item_id) is None
    assert "Clickable elements" in adapter.text(_shown(interaction))


async def test_deleting_the_last_of_several_selects_the_one_before_it(adapter: Adapter) -> None:
    session = adapter.session()
    first = session.library.new_draft(DraftKind.BUTTON, label="First")
    session.library.new_draft(DraftKind.BUTTON, label="Middle")
    last = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Last")
    session.active_item_id = last.id
    interaction = _interaction()

    await find_button(adapter.hub(session), "Delete dropdown").callback(interaction)

    remaining = [draft.id for draft in session.library.elements()]
    assert last.id not in remaining and session.active_item_id == remaining[-1] != first.id  # the middle one
    assert isinstance(_shown(interaction), adapter.hub_class)


async def test_deleting_a_placed_element_selects_the_next_in_the_list_of_elements(adapter: Adapter) -> None:
    session = adapter.session()
    unplaced = session.library.new_draft(DraftKind.BUTTON, label="Unplaced")
    placed = session.library.new_draft(DraftKind.BUTTON, label="Placed")
    _place(adapter, session, placed)
    session.active_item_id = placed.id  # the placed ones are listed last, so there is no next one - the one before

    await find_button(adapter.hub(session), "Delete button").callback(_interaction())

    assert session.library.get(placed.id) is None and session.active_item_id == unplaced.id


async def test_deleting_an_unplaced_element_selects_the_next_one_even_if_it_is_placed(adapter: Adapter) -> None:
    session = adapter.session()
    unplaced = session.library.new_draft(DraftKind.BUTTON, label="Unplaced")
    placed = session.library.new_draft(DraftKind.BUTTON, label="Placed")
    _place(adapter, session, placed)
    session.active_item_id = unplaced.id

    await find_button(adapter.hub(session), "Delete button").callback(_interaction())

    assert session.active_item_id == placed.id


def test_the_element_after_a_deleted_one_follows_the_order_of_the_list() -> None:
    library = InteractiveLibrary()
    first, second, third, fourth = (library.new_draft(DraftKind.BUTTON, label=name) for name in "ABCD")
    library.new_draft(DraftKind.FORM, label="Form", questions=[Question("Name?")])  # a form is no element
    placed = {third.id}

    def after(item_id: int) -> int | None:
        return element_after(library, item_id, lambda candidate: candidate in placed)

    # The list reads A, B, D, C: the ones that are not in the message come first.
    assert after(first.id) == second.id and after(second.id) == fourth.id
    assert after(fourth.id) == third.id and after(third.id) == fourth.id  # the last gives way to the one before
    assert after(9999) is None


def test_there_is_no_next_element_when_the_deleted_one_is_alone() -> None:
    library = InteractiveLibrary()
    only = library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES)

    assert element_after(library, only.id, lambda _item_id: False) is None


async def test_the_main_menu_always_opens_the_overview(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id
    interaction = _interaction()
    entry = "interactive" if adapter.name == "container" else "embed_buttons"

    if adapter.name == "container":
        main = container_gui.MainView(session)  # type: ignore[arg-type]
        menu = _select_offering(main, entry)
        await _choose(menu, entry)
    else:
        embed_main = embed_gui.EmbedBuilderGUI(session)  # type: ignore[arg-type]
        set_values(embed_main.edit_options, entry)
        await embed_main.edit_options.callback(interaction)

    assert session.active_item_id is None


def test_a_selected_dropdown_is_named_as_such(adapter: Adapter) -> None:
    session = adapter.session()
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Pick a game")
    session.active_item_id = select.id

    view = adapter.hub(session)

    assert "Edit dropdown" in adapter.text(view) and "Pick a game" in adapter.text(view)
    assert _label(view, "Delete dropdown") is not None and _label(view, "Delete button") is None


def test_a_link_button_counts_as_a_button(adapter: Adapter) -> None:
    session = adapter.session()
    _gamer, docs, _form = _fill(session)
    session.active_item_id = docs.id

    view = adapter.hub(session)

    assert "Edit button" in adapter.text(view) and _label(view, "Delete button") is not None


async def test_back_leads_from_a_selected_element_to_the_overview_and_from_there_to_the_main_screen(
    adapter: Adapter,
) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id

    first = _interaction()
    await find_button(adapter.hub(session), "Back").callback(first)
    overview = _shown(first)
    assert isinstance(overview, adapter.hub_class) and reread(session.active_item_id) is None
    assert "Clickable elements" in adapter.text(overview)

    second = _interaction()
    await find_button(overview, "Back").callback(second)
    assert not isinstance(_shown(second), adapter.hub_class)


def test_the_info_text_points_to_the_preview_of_the_element(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id

    text = adapter.text(adapter.hub(session))

    assert 'at the bottom left, next to the "Place" button' in text  # both builders show it there


def test_the_embed_builder_lists_the_parts_of_an_element_as_fields() -> None:
    session = _embed_session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id

    view = embed_views.InteractiveHubView(session)

    fields = view.info_embed.fields
    # How it looks is shown by the preview at the bottom, so it has no field of its own.
    assert [field.name for field in fields] == [f"`📍` - Placed?{BLANK_LINE}", "`🔐` - Who can use it", "`⚙️` - Actions"]
    assert [field.inline for field in fields] == [True, True, False]  # place and conditions side by side, actions below
    # The blank line above "Actions" comes from the row above it, which ends with a line that stays.
    assert fields[0].value == f"> ❌\n{BLANK_LINE}"
    assert fields[1].value == f"> All server members\n{BLANK_LINE}"
    assert (fields[2].value or "").startswith("> 1.") and "Application" in (
        fields[2].value or ""
    )  # the actions start right away
    assert "Appearance" not in (view.info_embed.description or "")  # the description only explains the screen


def test_the_embed_builder_lists_a_dropdown_with_its_options_as_fields() -> None:
    session = _embed_session()
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")
    select.add_option("Terraria")
    session.active_item_id = select.id

    view = embed_views.InteractiveHubView(session)

    fields = view.info_embed.fields
    names = [field.name for field in fields]
    empty = "\u200b"  # the empty third field of each of the first two rows
    assert names == [
        f"`📍` - Placed?{BLANK_LINE}",
        "`🔐` - Who can use it",
        empty,
        "`🔽` - Kind",
        "`☑️` - Choices",
        empty,
        "`🧩` - Options (2)",
    ]
    assert [field.inline for field in fields] == [True, True, True, True, True, True, False]
    assert fields[4].value == f"> 1 option\n{BLANK_LINE}"  # the blank line above the options
    assert (fields[6].value or "").splitlines()[0].startswith("> ") and "Minecraft" in (fields[6].value or "")
    assert (
        "Terraria" in (fields[6].value or "") and (fields[6].value or "").splitlines()[-1] != BLANK_LINE
    )  # nothing follows them


def test_the_embed_overview_shows_neither_fields_nor_a_preview() -> None:
    session = _embed_session()
    _fill(session)

    view = embed_views.InteractiveHubView(session)

    assert view.info_embed.fields == []
    assert not any(child.row == 4 for child in view.children)


@pytest.mark.parametrize("kind", ["button", "link"])
def test_the_embed_builder_shows_a_disabled_preview_of_a_button_by_the_place_button(kind: str) -> None:
    session = _embed_session()
    draft = {
        "button": lambda: session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮"),
        "link": lambda: session.library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com"),
    }[kind]()
    session.active_item_id = draft.id

    view = embed_views.InteractiveHubView(session)

    place = _label(view, "Place")
    (preview,) = [child for child in view.children if child.row == 3 and child is not place]
    assert preview.disabled is True  # type: ignore[attr-defined]
    shown = {"button": "Gamer", "link": "Docs"}[kind]
    assert shown in (getattr(preview, "label", None) or "")
    # The preview sits left of "Place", in the same row.
    assert place.row == 3  # type: ignore[union-attr]
    children = list(view.children)
    assert children.index(preview) < children.index(place)  # type: ignore[arg-type]


@pytest.mark.parametrize("options", [0, 2])
def test_a_dropdown_has_no_preview_so_the_only_dropdown_on_the_screen_is_the_list_of_elements(options: int) -> None:
    session = _embed_session()
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    for number in range(options):
        select.add_option(f"Option {number}")
    session.active_item_id = select.id

    view = embed_views.InteractiveHubView(session)

    (elements,) = _selects(view)
    assert elements.row == 2 and not elements.disabled
    assert not [child for child in view.children if child.row == 3 and child is not _label(view, "Place")]


def test_the_place_button_of_a_dropdown_follows_the_list_of_elements_directly() -> None:
    session = _embed_session()
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")
    session.active_item_id = select.id

    view = embed_views.InteractiveHubView(session)

    place = _label(view, "Place")
    assert place is not None and place.row == 3
    assert {child.row for child in view.children} == {0, 1, 2, 3}


def test_the_container_builder_previews_a_button_but_not_a_dropdown() -> None:
    session = _container_session()
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer")
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    select.add_option("Minecraft")

    def place_row(draft: ItemDraft) -> discord.ui.ActionRow:
        session.active_item_id = draft.id
        view = container_views.InteractiveHubView(session)
        box = view.children[0]
        assert not any(isinstance(child, discord.ui.ActionRow) for child in box.children)  # type: ignore[attr-defined]
        return view.children[-1]  # type: ignore[return-value]

    row = place_row(gamer)
    assert [getattr(child, "label", None) for child in row.children] == ["Gamer", "Place"]
    assert row.children[0].disabled and not row.children[1].disabled  # type: ignore[attr-defined]
    assert [getattr(child, "label", None) for child in place_row(select).children] == ["Place"]


def test_the_embed_overview_has_no_preview_and_no_place_button() -> None:
    session = _embed_session()
    _fill(session)

    view = embed_views.InteractiveHubView(session)

    assert {child.row for child in view.children} <= {0, 2}
    assert _label(view, "Place") is None


def test_the_screen_of_a_selected_element_has_a_pencil_in_its_title(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    select = session.library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")

    session.active_item_id = gamer.id
    assert "✏️ ~ Edit button" in adapter.text(adapter.hub(session))
    session.active_item_id = select.id
    assert "✏️ ~ Edit dropdown" in adapter.text(adapter.hub(session))


def _place(adapter: Adapter, session: BuilderSession | ContainerBuilderSession, draft: ItemDraft) -> None:
    if adapter.name == "embed":
        assert place_in_embed(session, draft, "new_row") is None  # type: ignore[arg-type]
    else:
        assert place_in_container(session, draft, "new_row:root") is None  # type: ignore[arg-type]


def test_placed_elements_are_listed_last(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, _form = _fill(session)
    extra = session.library.new_draft(DraftKind.BUTTON, label="Extra")
    _place(adapter, session, gamer)

    (dropdown,) = _selects(adapter.hub(session))

    assert [option.value for option in dropdown.options] == [str(docs.id), str(extra.id), str(gamer.id)]
    assert [option.description for option in dropdown.options] == [
        "Not placed yet.",
        "Not placed yet.",
        "Row 1 - placed in the message.",
    ]


def test_a_placed_element_says_its_row_before_that_it_is_placed(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, _form = _fill(session)
    extra = session.library.new_draft(DraftKind.BUTTON, label="Extra")
    _place(adapter, session, gamer)
    _place(adapter, session, docs)

    (dropdown,) = _selects(adapter.hub(session))

    descriptions = {option.value: option.description for option in dropdown.options}
    assert descriptions == {
        str(extra.id): "Not placed yet.",
        str(gamer.id): "Row 1 - placed in the message.",
        str(docs.id): "Row 2 - placed in the message.",
    }
    assert all(len(description or "") <= 100 for description in descriptions.values())


async def test_the_order_buttons_move_an_element_among_those_in_the_same_state(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, docs, _form = _fill(session)
    extra = session.library.new_draft(DraftKind.BUTTON, label="Extra")
    _place(adapter, session, gamer)

    session.active_item_id = gamer.id  # the only placed element: nothing to move it past
    view = adapter.hub(session)
    assert _label(view, "Up") is None and _label(view, "Down") is None

    session.active_item_id = docs.id
    view = adapter.hub(session)
    assert find_button(view, "Up").disabled is True and find_button(view, "Down").disabled is False
    await find_button(view, "Down").callback(_interaction())

    (dropdown,) = _selects(adapter.hub(session))
    assert [option.value for option in dropdown.options] == [str(extra.id), str(docs.id), str(gamer.id)]


def test_the_place_button_sits_below_the_dropdown(adapter: Adapter) -> None:
    session = adapter.session()
    gamer, _docs, _form = _fill(session)
    session.active_item_id = gamer.id

    view = adapter.hub(session)

    (dropdown,) = _selects(view)
    place = _label(view, "Place")
    assert place is not None
    if adapter.name == "embed":
        place_row, dropdown_row = place.row, dropdown.row
        assert place_row is not None and dropdown_row is not None and place_row > dropdown_row
        assert find_button(view, "Look").row == 1
    else:
        children = list(view.walk_children())
        assert children.index(place) > children.index(dropdown)
        look = _label(view, "Look")
        assert look is not None and children.index(look) < children.index(dropdown)


# ------------------------------------------------------------------ how the element is named


def test_the_description_names_a_button_in_a_code_span() -> None:
    button = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮")

    english = item_description(LANGUAGE, button, preview=False)
    german = item_description(SupportedLanguage.GERMAN, button, preview=False)

    assert english.startswith("› ") and "the button `🎮 Gamer`" in english
    assert german.startswith("› ") and "den Button `🎮 Gamer`" in german


def test_a_custom_emoji_is_left_out_of_the_name() -> None:
    library = InteractiveLibrary()
    wave = library.new_draft(DraftKind.BUTTON, label="Hi", emoji="<:wave:123456789>")
    only_emoji = library.new_draft(DraftKind.BUTTON, emoji="<a:party:987654321>")

    assert "`Hi`" in item_description(LANGUAGE, wave, preview=False) and "<:" not in item_description(
        LANGUAGE, wave, preview=False
    )
    assert "`Unnamed button`" in item_description(LANGUAGE, only_emoji, preview=False)
    assert draft_name(LANGUAGE, wave) == "<:wave:123456789> Hi"  # still written out where message text shows it
    assert draft_name(LANGUAGE, wave, plain=True) == "Hi"


def test_the_dropdown_of_elements_never_writes_a_custom_emoji_out() -> None:
    library = InteractiveLibrary()
    wave = library.new_draft(DraftKind.BUTTON, label="Hi", emoji="<:wave:123456789>")

    options = element_options(LANGUAGE, library, active_id=None, is_placed=lambda _item_id: False)

    assert options[0].label == "Hi" and str(wave.id) == options[0].value


def test_only_server_emojis_count_as_custom() -> None:
    assert is_custom_emoji("<:wave:123>") and is_custom_emoji("<a:party:456>")
    assert not is_custom_emoji("🎮") and not is_custom_emoji(None) and not is_custom_emoji("<:broken>")


@pytest.mark.parametrize(
    ("language", "placeholder", "mode", "expected"),
    [
        (SupportedLanguage.ENGLISH, "Pick a game", SelectMode.STRINGS, "the dropdown `Pick a game`"),
        (SupportedLanguage.ENGLISH, None, SelectMode.STRINGS, "the `Dropdown`"),
        (SupportedLanguage.ENGLISH, None, SelectMode.ROLES, "the `Role dropdown`"),
        (SupportedLanguage.GERMAN, "Wähle ein Spiel", SelectMode.STRINGS, "das Dropdown `Wähle ein Spiel`"),
        (SupportedLanguage.GERMAN, None, SelectMode.STRINGS, "das `Dropdown`"),
        (SupportedLanguage.GERMAN, None, SelectMode.ROLES, "das `Rollen-Dropdown`"),
    ],
)
def test_the_sentence_fits_a_dropdown_with_or_without_a_placeholder(
    language: SupportedLanguage, placeholder: str | None, mode: SelectMode, expected: str
) -> None:
    select = InteractiveLibrary().new_draft(DraftKind.SELECT, mode=mode, placeholder=placeholder)

    assert expected in item_description(language, select, preview=False)


def test_a_backtick_in_a_name_does_not_end_the_code_span() -> None:
    button = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="a`b")

    assert "`a'b`" in item_description(LANGUAGE, button, preview=False)


def test_the_preview_sentence_is_added_when_asked_for() -> None:
    button = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="Gamer")

    plain = item_description(LANGUAGE, button, preview=False)
    assert 'at the bottom left, next to the "Place" button' in item_description(LANGUAGE, button, preview=True)
    assert "preview" not in plain


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_only_buttons_point_to_a_preview(language: SupportedLanguage) -> None:
    library = InteractiveLibrary()
    button = library.new_draft(DraftKind.BUTTON, label="Gamer")
    link = library.new_draft(DraftKind.LINK, label="Docs", url="https://example.com")
    named = library.new_draft(DraftKind.SELECT, mode=SelectMode.STRINGS, placeholder="Games")
    unnamed = library.new_draft(DraftKind.SELECT, mode=SelectMode.ROLES)

    hint = hub_text(language, "item.preview")
    assert hint in item_description(language, button, preview=True)
    assert hint in item_description(language, link, preview=True)
    for select in (named, unnamed):
        assert hint not in item_description(language, select, preview=True)
        assert item_description(language, select, preview=True) == item_description(language, select, preview=False)


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_description_leaves_the_blank_line_below_it_to_the_screen(language: SupportedLanguage) -> None:
    # An embed adds its own blank line to keep its fields from starting right under the text; a container does not.
    button = InteractiveLibrary().new_draft(DraftKind.BUTTON, label="Gamer")

    assert "⠀" not in item_description(language, button, preview=True)


def test_a_role_in_the_conditions_moves_them_into_the_second_row_below_the_placement() -> None:
    session = _embed_session()
    gamer, _docs, _form = _fill(session)
    gamer.config.conditions.append(Condition(ConditionType.ROLE_REQUIRED, roles=(5, 6)))
    session.active_item_id = gamer.id

    fields = embed_views.InteractiveHubView(session).info_embed.fields

    assert [field.name for field in fields] == [f"`📍` - Placed?{BLANK_LINE}", "`🔐` - Who can use it", "`⚙️` - Actions"]
    assert [field.inline for field in fields] == [True, False, False]  # placement alone in the first row
    assert "<@&5>, <@&6>" in (fields[1].value or "")
    # Both of the fields that start a row of their own get a blank line above their name: it ends the field
    # right above each - the placement above the conditions, the conditions above the actions.
    assert (fields[0].value or "").endswith(BLANK_LINE) and (fields[1].value or "").endswith(BLANK_LINE)
    assert not (fields[2].value or "").endswith(BLANK_LINE)


def test_without_a_role_the_conditions_stay_beside_the_placement() -> None:
    session = _embed_session()
    gamer, _docs, _form = _fill(session)
    gamer.config.conditions.append(Condition(ConditionType.PERMISSIONS, permissions=("manage_roles",)))
    session.active_item_id = gamer.id

    fields = embed_views.InteractiveHubView(session).info_embed.fields

    assert [field.inline for field in fields] == [True, True, False]
    assert (fields[0].value or "").endswith(BLANK_LINE) and (fields[1].value or "").endswith(BLANK_LINE)

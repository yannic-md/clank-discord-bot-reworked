from discord import ButtonStyle, Interaction

from features.misc.builder.interactive.editor.action_screens import template_message, with_payload
from features.misc.builder.interactive.editor.screens.common import item_scope
from features.misc.builder.interactive.editor.screens.controls import (
    back_button,
    button,
    template_preview_button,
)
from features.misc.builder.interactive.editor.screens.host import Host
from features.misc.builder.interactive.editor.screens.spec import Screen
from features.misc.builder.interactive.messages import common
from features.misc.builder.interactive.models import Action, ActionType
from features.misc.builder.library.core.messages import error_text, lt
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateScope
from features.misc.builder.library.operations import snapshots
from features.misc.builder.library.ui.picker import TemplatePicker
from features.misc.builder.library.ui.size import items_size
from features.misc.builder.library.ui.template_screens import current_catalog, load_catalog, requester_of

PICKER_ROWS: int = 4
"""How many rows the picker may take: the screen keeps one for its own buttons, and a message has five."""


async def open_template_picker(
    host: Host, interaction: Interaction, item_id: int, *, option_key: str | None, index: int | None, action: Action
) -> None:
    """Load the templates and show the picker of a message action - which only takes those of the server."""
    session = host.session
    catalog = (await load_catalog(session)).only(TemplateScope.SERVER)
    if catalog.entry(session.action_picker.selected) is None:
        session.action_picker.selected = None
    await host.template_picker(interaction, item_id, option_key=option_key, index=index, action=action)


def template_picker_screen(
    host: Host,
    item_id: int,
    *,
    option_key: str | None = None,
    index: int | None = None,
    action: Action | None = None,
    error: str | None = None,
) -> Screen:
    """The screen on which a message action picks a template of the kind the builder makes. What is picked is taken as a
    snapshot: the action keeps sending it as it is now, whatever happens to the template later.

    `index` is the position of the action to change (`None` for a new one) and `action` the working copy so far."""
    session = host.session
    language = session.language
    draft, config, _ = item_scope(session, item_id, option_key)
    working = action if action is not None else config.actions[index] if index is not None else Action(ActionType.REPLY)

    catalog = current_catalog(session).only(TemplateScope.SERVER)  # only the templates of the server are for modules
    state = session.action_picker
    chosen = catalog.entry(state.selected)

    async def again(interaction: Interaction, problem: str | None = None) -> None:
        """Show this screen once more."""
        await host.template_picker(interaction, item_id, option_key=option_key, index=index, action=working, error=problem)

    async def on_back(interaction: Interaction) -> None:
        """Leave without taking a template."""
        await host.message_action(interaction, item_id, option_key=option_key, index=index, action=working)

    async def on_use(interaction: Interaction) -> None:
        """Take a snapshot of the chosen template as the message of the action."""
        entry = catalog.entry(state.selected)
        if entry is None:
            await again(interaction, lt(language, "picker.nothing_chosen"))
            return
        payload = await snapshots.take_server_snapshot(requester_of(session), entry)
        if isinstance(payload, LibraryError):
            await load_catalog(session)
            await again(interaction, error_text(language, payload))
            return
        await host.message_action(
            interaction, item_id, option_key=option_key, index=index, action=with_payload(working, payload)
        )

    async def on_preview(interaction: Interaction) -> None:
        """Show the chosen template as it would be sent."""
        entry = catalog.entry(state.selected)
        if entry is None:
            await again(interaction, lt(language, "picker.nothing_chosen"))
            return
        payload = await snapshots.take_server_snapshot(requester_of(session), entry)
        if isinstance(payload, LibraryError):
            await load_catalog(session)
            await again(interaction, error_text(language, payload))
            return

        questions = [question.label for question in draft.questions] if draft.is_form else []
        message = template_message(language, payload, session.slashcmd_author, session.slashcmd_channel, questions)
        if message is None:
            await again(interaction, common(language, "info.preview.empty"))
            return

        async def on_preview_back(back_interaction: Interaction) -> None:
            """Leave the preview and go back to the picker."""
            await again(back_interaction)

        await host.template_preview(interaction, message, on_preview_back)

    async def on_select(interaction: Interaction, _entry: LibraryEntry) -> None:
        """A template was chosen: show the screen with it marked (the picker has marked it - the entry is not needed)."""
        await again(interaction)

    back = back_button(language, on_back)
    use = button(
        "use", on_use, label=lt(language, "picker.use"), style=ButtonStyle.green, emoji="✅", disabled=chosen is None
    )
    preview = template_preview_button(language, on_preview) if chosen is not None else None
    page = Screen(lt(language, "picker.title"), lt(language, "picker.description"), error=error)
    shown = [back, use, *([preview] if preview is not None else [])]
    picker = TemplatePicker(
        language,
        catalog,
        state,
        kinds=(host.template_kind,),
        max_rows=PICKER_ROWS,
        on_select=on_select,
        refresh=again,
        with_owners=False,  # every template here is the server's
        search_in_row=False,  # the search is next to "back"
        # the texts of the screen count as well (a builder that shows them as text and not in an embed)
        reserved=items_size(control.item for control in shown) + len(page.title) + len(page.body) + len(error or ""),
    )

    page.add(0, back)
    if (search := picker.search_control()) is not None:
        page.add(0, search)
    page.add(0, use)
    if preview is not None:
        page.add(0, preview)

    for number, controls in enumerate(picker.rows(), start=1):
        for control in controls:
            page.add(number, control)
    return page

from types import SimpleNamespace
from typing import Any

import discord
import pytest
from discord.ui import ActionRow, Button, Container, TextDisplay

from core.discord_api.limits import MAX_EMBED_COUNT, MAX_EMBED_GLOBAL_TEXT, MAX_V2_TOTAL_COMPONENTS, MAX_V2_TOTAL_TEXT_LENGTH
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, ComponentNode
from features.misc.builder.container.util.templates import node_to_data
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.draft import DraftKind, InteractiveLibrary
from features.misc.builder.interactive.models import Action, ActionType, MessagePayload, PayloadKind, Question
from tests.interactive.screen_support import (
    AnyView,
    button_item,
    children_of,
    click_button,
    container_session,
    embed_session,
    shown_view,
    view_text,
)

BACK_ROW = 2
"""What the button below a preview takes of the 40 components of a Components V2 message: its row and the button."""


@pytest.fixture
def embed_screens() -> SimpleNamespace:
    """The session and the screens of the embed builder."""
    return SimpleNamespace(name="embed", session=embed_session(), views=embed_views)


@pytest.fixture
def container_screens() -> SimpleNamespace:
    """The session and the screens of the container builder."""
    return SimpleNamespace(name="container", session=container_session(), views=container_views)


def _embed_payload(
    *, count: int = 1, text: str = "Text for {user.name}", description: str = "Welcome {user.name}"
) -> MessagePayload:
    embeds = [discord.Embed(title=f"Hi {{user.name}} {number}", description=description) for number in range(count)]
    return MessagePayload(text, PayloadKind.EMBED, "Welcome", [dict(embed.to_dict()) for embed in embeds])


def _container_payload(*contents: str) -> MessagePayload:
    texts = [
        ComponentNode(id=number, kind=ComponentKind.TEXT_DISPLAY, content=content)
        for number, content in enumerate(contents, 2)
    ]
    box = ComponentNode(id=1, kind=ComponentKind.CONTAINER, children=texts)
    return MessagePayload("", PayloadKind.CONTAINER, "Rules", [node_to_data(box, InteractiveLibrary())])


def _template(screens: SimpleNamespace, *contents: str) -> MessagePayload:
    """A template of the kind the builder of `screens` makes."""
    if screens.name == "embed":
        return _embed_payload(description=contents[0] if contents else "Welcome {user.name}")
    return _container_payload(*(contents or ("Welcome {user.name}",)))


def _action_screen(screens: SimpleNamespace, payload: MessagePayload | None) -> Any:
    button = button_item(screens)
    return screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY, payload=payload))


def _buttons(view: AnyView) -> list[str]:
    return [str(child.label) for child in view.walk_children() if isinstance(child, Button)]


def _count_components(components: list[dict[str, Any]]) -> int:
    """How many components Discord counts in these payloads: every one of them and everything inside."""
    return sum(
        1 + _count_components(c.get("components", []) + ([c["accessory"]] if "accessory" in c else [])) for c in components
    )


async def _open_preview(screens: SimpleNamespace, payload: MessagePayload) -> Any:
    opened = await click_button(_action_screen(screens, payload), "Preview")
    return shown_view(opened)


# ------------------------------------------------------------------ when the button is there


def test_the_button_is_there_for_a_template_of_the_builder(screens: SimpleNamespace) -> None:
    view = _action_screen(screens, _template(screens))

    assert "Preview" in _buttons(view)
    assert _buttons(view).index("Preview") == _buttons(view).index("Template") + 1  # next to taking a template
    assert _buttons(view)[-1] == "Save"


@pytest.mark.parametrize("plain", [None, MessagePayload("Hello {user}")])
def test_the_button_is_missing_while_there_is_no_template(screens: SimpleNamespace, plain: MessagePayload | None) -> None:
    assert "Preview" not in _buttons(_action_screen(screens, plain))


def test_a_template_of_the_other_builder_has_nothing_to_show_here(screens: SimpleNamespace) -> None:
    other = _container_payload("x") if screens.name == "embed" else _embed_payload()

    assert "Preview" not in _buttons(_action_screen(screens, other))


# ------------------------------------------------------------------ what it shows


async def test_the_preview_shows_the_template_alone_with_the_variables_filled(screens: SimpleNamespace) -> None:
    preview = await _open_preview(screens, _template(screens))

    text = view_text(preview)
    assert "Welcome Yannic" in text
    assert "{user" not in text  # the test data stands in for the variables
    for other in ("Save", "Edit message", "Add an action", "Message action"):
        assert other not in text and other not in _buttons(preview)
    assert _buttons(preview) == ["Back"]


async def test_the_embed_preview_is_the_text_and_the_embeds_of_the_template(embed_screens: SimpleNamespace) -> None:
    preview = await _open_preview(embed_screens, _embed_payload(count=3))

    assert preview.content == "Text for Yannic"
    assert [embed.title for embed in preview.embeds] == ["Hi Yannic 0", "Hi Yannic 1", "Hi Yannic 2"]


async def test_the_container_preview_is_the_components_of_the_template_with_the_button_last(
    container_screens: SimpleNamespace,
) -> None:
    preview = await _open_preview(container_screens, _container_payload("First {user.name}", "Second"))

    first, last = preview.children[0], preview.children[-1]
    assert isinstance(first, Container)
    assert [c.content for c in first.children] == ["First Yannic", "Second"]  # type: ignore[attr-defined]
    assert isinstance(last, ActionRow)
    assert [b.label for b in last.children] == ["Back"]  # type: ignore[attr-defined]
    assert len(preview.children) == 2  # the template, and the row with the button - nothing else


async def test_the_preview_uses_the_questions_of_a_form_for_its_answers(screens: SimpleNamespace) -> None:
    form = screens.session.library.new_draft(DraftKind.FORM, label="Apply", questions=[Question("Name?"), Question("Why?")])
    view = screens.views.MessageActionView(
        screens.session, form.id, action=Action(ActionType.REPLY, payload=_template(screens, "{answers}"))
    )

    opened = await click_button(view, "Preview")

    text = view_text(shown_view(opened))
    assert "Name?" in text and "Why?" in text and "{answers}" not in text


# ------------------------------------------------------------------ going back


async def test_back_leads_to_the_action_as_it_was_left(screens: SimpleNamespace) -> None:
    button = button_item(screens)
    payload = _template(screens)
    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.DM_USER, payload=payload))
    preview = shown_view(await click_button(view, "Preview"))

    back = await click_button(preview, "Back")

    returned = shown_view(back)
    assert isinstance(returned, screens.views.MessageActionView)
    assert "`SEND DIRECT MESSAGE`" in view_text(returned)  # the type that was chosen is still the one
    assert "Preview" in _buttons(returned)  # and the message is still the template
    assert button.config.actions == []  # nothing was saved on the way


# ------------------------------------------------------------------ nothing to show


async def test_a_template_without_anything_to_show_is_told_so(screens: SimpleNamespace) -> None:
    kind = PayloadKind.EMBED if screens.name == "embed" else PayloadKind.CONTAINER
    empty = MessagePayload("", kind, "Empty", [])

    opened = await click_button(_action_screen(screens, empty), "Preview")

    assert isinstance(shown_view(opened), screens.views.MessageActionView)
    assert "nothing to show" in view_text(shown_view(opened))


# ------------------------------------------------------------------ the limits of Discord


def test_the_button_row_fits_next_to_the_most_a_container_template_can_hold() -> None:
    assert MAX_USER_COMPONENTS + BACK_ROW <= MAX_V2_TOTAL_COMPONENTS  # 33 + 2 <= 40


async def test_the_fullest_container_template_still_fits_with_the_button(container_screens: SimpleNamespace) -> None:
    # one container with as many texts as the builder lets a message have: MAX_USER_COMPONENTS - 1, plus the container
    payload = _container_payload(*[f"Line {number}" for number in range(MAX_USER_COMPONENTS - 1)])

    preview = await _open_preview(container_screens, payload)

    components = preview.to_components()
    assert _count_components(components) == MAX_USER_COMPONENTS + BACK_ROW
    assert _count_components(components) <= MAX_V2_TOTAL_COMPONENTS
    assert _buttons(preview) == ["Back"]


async def test_a_hand_edited_template_with_more_components_is_cut_before_the_preview(
    container_screens: SimpleNamespace,
) -> None:
    """The components of a template are cut down to the budget of the builder when they are rebuilt, whatever was
    stored: the preview cannot outgrow the message."""
    payload = _container_payload(*[f"Line {number}" for number in range(MAX_V2_TOTAL_COMPONENTS + 5)])

    preview = await _open_preview(container_screens, payload)

    assert _count_components(preview.to_components()) == MAX_USER_COMPONENTS + BACK_ROW


async def test_the_most_text_a_message_holds_is_no_problem_for_the_button(container_screens: SimpleNamespace) -> None:
    payload = _container_payload("x" * (MAX_V2_TOTAL_TEXT_LENGTH - 20) + "{user.joined}")  # the variable grows it

    preview = await _open_preview(container_screens, payload)

    texts = [child.content for child in preview.walk_children() if isinstance(child, TextDisplay)]
    assert 0 < sum(len(text) for text in texts) <= MAX_V2_TOTAL_TEXT_LENGTH  # the label of the button is no text
    assert _buttons(preview) == ["Back"]


async def test_ten_embeds_fit_with_the_button_because_it_is_no_embed(embed_screens: SimpleNamespace) -> None:
    payload = _embed_payload(count=MAX_EMBED_COUNT, description="d" * 500)

    preview = await _open_preview(embed_screens, payload)

    assert len(preview.embeds) == MAX_EMBED_COUNT
    assert sum(len(embed) for embed in preview.embeds) <= MAX_EMBED_GLOBAL_TEXT
    assert _buttons(preview) == ["Back"] and len(children_of(preview, Button)) == 1


async def test_the_embeds_of_a_preview_stay_within_the_limit_when_the_variables_make_them_longer(
    embed_screens: SimpleNamespace,
) -> None:
    payload = _embed_payload(count=MAX_EMBED_COUNT, description="{user.joined} " * 40)  # filled in, longer than stored

    preview = await _open_preview(embed_screens, payload)

    assert sum(len(embed) for embed in preview.embeds) <= MAX_EMBED_GLOBAL_TEXT

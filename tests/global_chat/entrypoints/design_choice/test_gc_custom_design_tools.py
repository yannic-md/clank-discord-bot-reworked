from collections.abc import Mapping
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, InteractionResponseType, SeparatorSpacing
from discord.ui import Button, Container, Separator, TextDisplay

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.stats import ServerStats
from features.global_chat.delivery.outgoing import OutgoingFile
from features.global_chat.designs.custom.check import required_state
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.variables import PICTURE_VARIABLES, TEXT_VARIABLES
from features.global_chat.entrypoints.commands.design_choice import custom_design as command_module
from features.global_chat.entrypoints.commands.design_choice import custom_design_tools as module
from features.global_chat.previews.status_avatar import AuthorPicture
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, ComponentNode
from features.misc.builder.container.views.base import component_count
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from tests.global_chat.command_support import admin_interaction
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN
ENGLISH = SupportedLanguage.ENGLISH
BOTH_KINDS = [PayloadKind.CONTAINER, PayloadKind.EMBED]


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    runtime.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, None)
    picture = OutgoingFile("avatar.webp", b"drawn")
    runtime.avatars.picture_of = AsyncMock(return_value=AuthorPicture(picture, picture))
    monkeypatch.setattr(module, "get_runtime", lambda: runtime)
    monkeypatch.setattr(command_module, "get_runtime", lambda: runtime)
    connect(runtime, 1, 10, language=GERMAN)
    return runtime


def _click() -> MagicMock:
    """An interaction that knows afterwards whether it was deferred (as a real one does)."""
    interaction = admin_interaction()

    async def defer() -> None:
        interaction.response.type = InteractionResponseType.deferred_message_update

    interaction.response.defer = AsyncMock(side_effect=defer)
    interaction.edit_original_response = AsyncMock()
    return interaction


async def _builder(kind: PayloadKind, template: CustomTemplate | None = None) -> Any:
    interaction = _click()
    await command_module.open_design_builder(interaction, GERMAN, GERMAN, kind, template)
    return last_await(interaction.response.send_message).kwargs["view"]


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.design.custom.{key}", **variables)


def _buttons(view: Any) -> dict[str, Button[Any]]:
    children = view.walk_children() if hasattr(view, "walk_children") else view.children
    found: dict[str, Button[Any]] = {}
    for child in children:
        if isinstance(child, Button):
            label: str | None = child.label
            if label:
                found[label] = child
    return found


def _line(number: int) -> dict[str, object]:
    return {"kind": "text_display", "content": f"Line {number}"}


def _shown(view: Any) -> str:
    """Every text the screen shows of the message."""
    if isinstance(view, MainView):
        return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))
    return "\n".join(f"{view.content or ''}\n{embed.to_dict()}" for embed in view.embeds)


@pytest.mark.parametrize("kind", BOTH_KINDS)
async def test_the_builder_has_a_switch_for_sample_data_and_a_button_for_the_variables(
    runtime: Any, kind: PayloadKind
) -> None:
    view = await _builder(kind)

    buttons = _buttons(view)
    assert {_text("tools.sample_off"), _text("tools.variables")} <= set(buttons)
    assert "{message}" in _shown(view)
    sample, variables = buttons[_text("tools.sample_off")], buttons[_text("tools.variables")]
    assert sample.style is ButtonStyle.gray
    assert variables.style is ButtonStyle.blurple and str(variables.emoji) == "✅"  # (the example has all that is required)


@pytest.mark.parametrize("kind", BOTH_KINDS)
async def test_the_switch_shows_sample_data_and_takes_it_away_again(runtime: Any, kind: PayloadKind) -> None:
    view = await _builder(kind)
    on = _click()

    await _buttons(view)[_text("tools.sample_off")].callback(on)

    on.response.defer.assert_awaited_once_with()
    changes = last_await(on.edit_original_response).kwargs
    sample = changes["view"]
    shown = _shown(sample)
    assert translate(GERMAN, "global_chat.design.sample.text") in shown and "{message}" not in shown
    assert "Home" in shown and [file.filename for file in changes["attachments"]] == ["avatar.webp"]
    assert _buttons(sample)[_text("tools.sample_on")].style is ButtonStyle.blurple
    assert _buttons(sample)[_text("tools.variables")].style is ButtonStyle.blurple
    # what was built did not change
    built = sample.session.components if kind is PayloadKind.CONTAINER else sample.session.embeds
    assert "{message}" in str([item.to_dict() if kind is PayloadKind.EMBED else item for item in built])

    off = _click()
    await _buttons(sample)[_text("tools.sample_on")].callback(off)

    changes = last_await(off.response.edit_message).kwargs
    assert changes["attachments"] == [] and "{message}" in _shown(changes["view"])
    off.response.defer.assert_not_awaited()


async def test_the_sample_shows_where_the_media_of_a_message_goes(runtime: Any) -> None:
    template = example_template(PayloadKind.EMBED, GERMAN)

    sample = await module.sample_of(_click(), GERMAN, GERMAN, MessagePayload("", PayloadKind.EMBED, None, template.data))

    assert not isinstance(sample, str)
    assert sample.embeds[0].image.url == module.SAMPLE_PICTURE and not sample.items


@pytest.mark.parametrize("kind", BOTH_KINDS)
async def test_a_sample_that_cannot_be_shown_is_told_on_the_builder(runtime: Any, kind: PayloadKind) -> None:
    view = await _builder(kind)
    runtime.registry.remove(1)
    click = _click()

    await _buttons(view)[_text("tools.sample_off")].callback(click)

    changes = last_await(click.edit_original_response).kwargs
    told = translate(GERMAN, "global_chat.design.not_connected")
    if kind is PayloadKind.CONTAINER:
        assert told in _shown(changes["view"])
    else:
        assert changes["embeds"][-1].description == told


async def test_a_template_that_is_too_long_has_no_sample(runtime: Any) -> None:
    nodes: list[dict[str, object]] = [
        {"kind": "text_display", "content": "a" * 4000},
        {"kind": "text_display", "content": "{sent_by}"},
    ]

    sample = await module.sample_of(_click(), GERMAN, GERMAN, MessagePayload("", PayloadKind.CONTAINER, None, nodes))

    assert sample == _text("problem.too_long", names="")


async def test_a_sample_without_room_beside_the_controls_is_not_shown(runtime: Any) -> None:
    nodes: list[dict[str, object]] = [_line(number) for number in range(31)]
    view = await _builder(PayloadKind.CONTAINER, CustomTemplate.of(PayloadKind.CONTAINER, "", nodes))
    click = _click()

    await _buttons(view)[_text("tools.sample_off")].callback(click)

    shown = last_await(click.edit_original_response).kwargs["view"]
    click.followup.send.assert_awaited_once_with(_text("tools.too_large"), ephemeral=True)  # (no room for a box)
    assert shown.sample is None and "Line 30" in _shown(shown)


async def test_a_builder_that_is_full_keeps_the_variables_and_drops_the_switch(runtime: Any) -> None:
    view = await _builder(PayloadKind.CONTAINER)
    view.session.components = [
        ComponentNode(id=number, kind=ComponentKind.SEPARATOR) for number in range(MAX_USER_COMPONENTS)
    ]

    full = MainView(view.session)

    assert _text("tools.sample_off") not in _buttons(full) and _text("tools.variables") in _buttons(full)
    assert component_count(full) <= 40


@pytest.mark.parametrize("content", ["{message}", "`{message}` {user.name} {sent_by} {server.name} {server.join}"])
@pytest.mark.parametrize("kind", BOTH_KINDS)
async def test_the_button_of_the_variables_stays_grey_while_something_required_is_not_shown(
    runtime: Any, kind: PayloadKind, content: str
) -> None:
    """Missing and hidden alike."""
    data: Mapping[str, object] = (
        {"kind": "text_display", "content": content} if kind is PayloadKind.CONTAINER else {"description": content}
    )
    view = await _builder(kind, CustomTemplate.of(kind, "", [dict(data)]))

    variables = _buttons(view)[_text("tools.variables")]

    assert variables.style is ButtonStyle.gray and str(variables.emoji) == "🔤"


async def _choose(view: Any, category: str) -> str:
    """Pick `category` in the dropdown of the variables answer; returns what it says then."""
    view.category._values = [category]  # what Discord sends back
    click = _click()
    await view.category.callback(click)
    click.response.edit_message.assert_awaited_once_with(view=view)
    return _answer(view)


def _answer(view: Any) -> str:
    return "\n".join(item.content for item in view.walk_children() if isinstance(item, TextDisplay))


@pytest.mark.parametrize("kind", BOTH_KINDS)
async def test_the_variables_start_with_the_required_ones_and_are_all_found_by_category(
    runtime: Any, kind: PayloadKind
) -> None:
    view = await _builder(kind)
    click = _click()

    await _buttons(view)[_text("tools.variables")].callback(click)

    sent = last_await(click.response.send_message).kwargs
    assert sent["ephemeral"] is True
    answer = sent["view"]
    overview = _answer(answer)
    assert _text("variables.intro") in overview and overview.count("> `✅` - ") == 6 and "`❌`" not in overview
    assert [option.value for option in answer.category.options] == list(module.CATEGORY_EMOJIS)
    assert [option.description for option in answer.category.options] == [
        _text(f"variables.categories.{name}.description") for name in module.CATEGORY_EMOJIS
    ]
    container, row = answer.children  # (the dropdown stands below the container, not in it)
    assert isinstance(container, Container) and list(row.children) == [answer.category]
    (line,) = (item for item in container.children if isinstance(item, Separator))
    assert line.spacing is SeparatorSpacing.large and line.visible
    assert [option.value for option in answer.category.options if option.default] == [module.OVERVIEW]

    listed = ""
    for group, _ in module.VARIABLE_GROUPS:
        shown = await _choose(answer, group)
        assert _text(f"variables.categories.{group}.info") in shown and "`✅`" not in shown
        assert [option.value for option in answer.category.options if option.default] == [group]
        listed += shown
    assert all(f"`{{{name}}}`" in listed for name in (*TEXT_VARIABLES, *PICTURE_VARIABLES))

    assert await _choose(answer, module.OVERVIEW) == overview


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_category_of_the_variables_fits_into_a_message(language: SupportedLanguage) -> None:
    template = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": "{a}" * 100}])
    answer = module.VariablesView(language, language, template)

    for category in module.CATEGORY_EMOJIS:
        answer.show(category)
        assert len(_answer(answer)) <= 2000

    listed = [name for _, entries in module.VARIABLE_GROUPS for names in entries for name in names]
    assert sorted(listed) == sorted((*TEXT_VARIABLES, *PICTURE_VARIABLES))


def test_the_overview_says_what_is_missing_hidden_and_wrong() -> None:
    nodes: list[dict[str, object]] = [{"kind": "text_display", "content": "`{sent_by}` {user.name} {nothing}"}]
    template = CustomTemplate.of(PayloadKind.CONTAINER, "", nodes)

    missing, hidden = required_state(template)
    _, body = module.overview_texts(GERMAN, GERMAN, template)

    assert missing == ("server.name", "server.invite", "message", "user.avatar") and hidden == ("sent_by",)
    about = _text("variables.required_about.sent_by")
    assert f"> `❌` - `{{sent_by}}` — {about} ({_text('variables.hidden')})" in body
    assert f"> `❌` - `{{message}}` — {_text('variables.required_about.message')}" in body
    assert f"> `✅` - `{{user.name}}` — {_text('variables.required_about.user_name')}" in body
    assert _text("problem.unknown", names="`{nothing}`") in body


def test_the_placeholders_that_are_only_missing_are_not_told_twice() -> None:
    _, body = module.overview_texts(GERMAN, GERMAN, CustomTemplate.of(PayloadKind.CONTAINER, "", []))

    assert body.count("`❌`") == 6 and _text("problem.empty", names="") not in body

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.ui import Button, LayoutView, TextDisplay

from core.enums.global_chat import MessageDesign
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.stats import ServerStats
from features.global_chat.designs.custom.example import example_template
from features.global_chat.designs.custom.variables import STAND_INS
from features.global_chat.entrypoints.commands.design_choice import custom_design as module
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.embed.views import EmbedBuilderGUI
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.session import HandOver, with_stand_ins
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.queue_support import last_await
from tests.global_chat.runtime_support import connect, make_runtime

GERMAN = SupportedLanguage.GERMAN
ENGLISH = SupportedLanguage.ENGLISH


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Any:
    runtime = make_runtime()
    runtime.stats.get.return_value = ServerStats(1, "Home", None, 100, 2, None)
    runtime.avatars.picture_of = AsyncMock(return_value=None)
    patch_commands(monkeypatch, "get_runtime", lambda: runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    monkeypatch.setattr(module, "get_runtime", lambda: runtime)
    monkeypatch.setattr(module, "get_language", AsyncMock(return_value=GERMAN))
    return runtime


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock()
    monkeypatch.setattr(module, "set_guild_custom_design", mock)
    return mock


def _text(key: str, **variables: Any) -> str:
    return translate(GERMAN, f"global_chat.design.custom.{key}", **variables)


def _payload(kind: PayloadKind, template: CustomTemplate) -> MessagePayload:
    return MessagePayload(template.content, kind, None, template.data)


async def _modal(runtime: Any, **fields: Any) -> tuple[Any, MagicMock]:
    connect(runtime, 1, 10, language=GERMAN, **fields)
    interaction = admin_interaction()
    await module.ask_design(interaction)
    modal = last_await(interaction.response.send_modal).args[0]
    modal.design_input._values = ["custom"]  # what Discord sends back
    return modal, interaction


async def test_a_server_that_is_not_connected_is_told_so(runtime: Any) -> None:
    interaction = admin_interaction()

    await module.ask_design(interaction)

    interaction.response.send_message.assert_awaited_once_with(
        translate(GERMAN, "global_chat.design.not_connected"), ephemeral=True
    )
    interaction.response.send_modal.assert_not_awaited()


async def test_the_window_asks_for_the_design_the_language_and_the_builder(runtime: Any) -> None:
    modal, _ = await _modal(runtime, design=MessageDesign.CLASSIC)

    assert modal.title == translate(GERMAN, "global_chat.setup_menu.design_modal.title")
    assert [child.component for child in modal.children] == [modal.design_input, modal.language_input, modal.how_input]
    assert [option.value for option in modal.design_input.options if option.default] == ["classic"]
    assert [(option.value, option.default) for option in modal.language_input.options] == [("de", True), ("en", False)]
    assert [(option.value, option.default) for option in modal.how_input.options] == [
        ("container", True),
        ("embed", False),
    ]


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_design_of_the_window_is_described(
    runtime: Any, monkeypatch: pytest.MonkeyPatch, language: SupportedLanguage
) -> None:
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=language))

    modal, _ = await _modal(runtime)

    described = {option.value: option.description for option in modal.design_input.options}
    assert described == {
        value: translate(language, f"global_chat.setup_menu.design_modal.descriptions.{value}")
        for value, _ in module.DESIGN_OPTIONS
    }
    assert all("global_chat." not in text and len(text) <= 100 for text in described.values())


async def test_the_window_starts_with_the_builder_of_the_template_the_server_has(runtime: Any) -> None:
    connect(runtime, 1, 10, language=GERMAN)
    runtime.registry.set_custom_design(1, GERMAN, example_template(PayloadKind.EMBED, GERMAN))
    interaction = admin_interaction()

    await module.ask_design(interaction)

    modal = last_await(interaction.response.send_modal).args[0]
    assert [option.default for option in modal.how_input.options] == [False, True]


# noinspection PyUnresolvedReferences
async def test_a_design_of_the_bot_is_previewed_without_the_builder(runtime: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "show_design", show := AsyncMock())
    modal, _ = await _modal(runtime)
    modal.design_input._values = ["compact"]
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    show.assert_awaited_once_with(interaction, "compact")
    interaction.response.send_message.assert_not_awaited()


@pytest.mark.parametrize(("kind", "view_type"), [("container", MainView), ("embed", EmbedBuilderGUI)])
async def test_the_builder_opens_with_an_example_and_can_only_hand_it_over(
    runtime: Any, kind: str, view_type: type[MainView] | type[EmbedBuilderGUI]
) -> None:
    modal, _ = await _modal(runtime)
    modal.how_input._value = kind  # what Discord sends back
    modal.language_input._values = ["de"]
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    sent = last_await(interaction.response.send_message)
    view: Any = sent.kwargs["view"]
    assert type(view).__name__ == view_type.__name__ and sent.kwargs["ephemeral"] is True
    hand_over: HandOver | None = view.session.hand_over
    assert hand_over is not None and hand_over.label == _text("set") and hand_over.stand_ins == STAND_INS
    buttons = [child.label for child in view.walk_children() if isinstance(child, Button)]
    assert _text("set") in buttons
    if kind == "embed":
        assert view.session.embeds[0].description is not None
        assert "{message}" in view.session.embeds[0].description
    else:
        assert view.session.components


async def test_the_builder_starts_with_the_template_of_the_server(runtime: Any) -> None:
    connect(runtime, 1, 10, language=GERMAN)
    own = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": "mine"}])
    runtime.registry.set_custom_design(1, GERMAN, own)
    interaction = admin_interaction()

    await module.open_design_builder(interaction, GERMAN, GERMAN, PayloadKind.CONTAINER)

    view = last_await(interaction.response.send_message).kwargs["view"]
    assert [node.content for node in view.session.components] == ["mine"]


async def test_the_builder_of_another_language_starts_with_the_template_of_that_language(runtime: Any) -> None:
    modal, _ = await _modal(runtime)
    english = CustomTemplate.of(PayloadKind.CONTAINER, "", [{"kind": "text_display", "content": "mine"}])
    runtime.registry.set_custom_design(1, ENGLISH, english)
    modal.language_input._values = ["en"]
    interaction = admin_interaction()

    await modal.on_submit(interaction)

    view = last_await(interaction.response.send_message).kwargs["view"]
    assert [node.content for node in view.session.components] == ["mine"]


@pytest.mark.parametrize(("own", "note"), [(False, "question_default"), (True, "question_kept")])
async def test_a_design_for_another_language_says_what_the_server_is_sent_meanwhile(
    runtime: Any, stored: AsyncMock, own: bool, note: str
) -> None:
    connect(runtime, 1, 10, language=GERMAN, design=MessageDesign.CLASSIC)
    german = example_template(PayloadKind.EMBED, GERMAN)
    if own:
        runtime.registry.set_custom_design(1, GERMAN, german)
    template = example_template(PayloadKind.CONTAINER, ENGLISH)
    interaction = admin_interaction()

    assert await module.take_design(interaction, GERMAN, ENGLISH, _payload(PayloadKind.CONTAINER, template)) is None

    preview, question = interaction.followup.send.await_args_list
    shown = [item.content for item in preview.kwargs["view"].walk_children() if isinstance(item, TextDisplay)]
    assert any(translate(ENGLISH, "global_chat.design.sample.text") in content for content in shown)
    assert question.kwargs["content"] == f"{_text('question', target='Englisch')}\n{_text(note, server='Deutsch')}"

    await _buttons(question.kwargs["view"])[0].callback(admin_interaction())

    stored.assert_awaited_once_with(1, template.design, ENGLISH, template.to_data())
    config = runtime.registry.get(1)
    assert config.customs[ENGLISH] == template and config.custom == (german if own else None)
    assert config.shown_design is (german.design if own else MessageDesign.CONTAINER)


async def test_a_builder_cannot_be_opened_without_a_channel(runtime: Any) -> None:
    interaction = admin_interaction()
    interaction.channel = None

    await module.open_design_builder(interaction, GERMAN, GERMAN, PayloadKind.CONTAINER)

    interaction.response.send_message.assert_awaited_once_with(_text("no_channel"), ephemeral=True)


async def test_a_template_that_is_missing_something_stays_in_the_builder(runtime: Any, stored: AsyncMock) -> None:
    connect(runtime, 1, 10, language=GERMAN)
    interaction = admin_interaction()
    payload = MessagePayload("", PayloadKind.CONTAINER, None, [{"kind": "text_display", "content": "{message}"}])

    problem = await module.take_design(interaction, GERMAN, GERMAN, payload)

    assert problem is not None and "`{user.name}`" in problem and "`{user.avatar}`" in problem
    interaction.followup.send.assert_not_awaited()
    stored.assert_not_awaited()


async def test_a_server_that_left_is_told_so_instead(runtime: Any) -> None:
    template = example_template(PayloadKind.CONTAINER, GERMAN)

    problem = await module.take_design(admin_interaction(), GERMAN, GERMAN, _payload(PayloadKind.CONTAINER, template))

    assert problem == translate(GERMAN, "global_chat.design.not_connected")


async def _ask(runtime: Any, kind: PayloadKind) -> tuple[Any, MagicMock]:
    """Hand over the example of `kind`; returns the question that follows the sample message."""
    connect(runtime, 1, 10, language=GERMAN, design=MessageDesign.CLASSIC)
    interaction = admin_interaction()
    interaction.guild.get_member.return_value = interaction.user

    problem = await module.take_design(interaction, GERMAN, GERMAN, _payload(kind, example_template(kind, GERMAN)))

    assert problem is None
    interaction.delete_original_response.assert_awaited_once_with()
    preview, question = interaction.followup.send.await_args_list
    if kind is PayloadKind.CONTAINER:
        assert isinstance(preview.kwargs["view"], LayoutView)
    else:
        assert preview.kwargs["embeds"]
    assert question.kwargs["content"] == _text("question", target="Deutsch") and question.kwargs["ephemeral"] is True
    return question.kwargs["view"], interaction


def _buttons(view: Any) -> list[Button[Any]]:
    return [child for child in view.children if isinstance(child, Button)]


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
async def test_yes_stores_the_template_and_uses_it(runtime: Any, stored: AsyncMock, kind: PayloadKind) -> None:
    question, _ = await _ask(runtime, kind)
    apply, edit, cancel = _buttons(question)
    assert [button.label for button in (apply, edit, cancel)] == [
        _text("apply"),
        _text("edit"),
        translate(GERMAN, "global_chat.design.cancel"),
    ]
    click = admin_interaction()

    await apply.callback(click)

    template = example_template(kind, GERMAN)
    stored.assert_awaited_once_with(1, template.design, GERMAN, template.to_data())
    config = runtime.registry.get(1)
    assert config.design is template.design and config.custom == template
    name = translate(GERMAN, f"global_chat.design.names.{template.design.value}")
    click.response.edit_message.assert_awaited_once_with(
        content=translate(GERMAN, "global_chat.design.saved", name=name), view=None
    )


async def test_a_design_that_cannot_be_stored_is_not_used(runtime: Any, stored: AsyncMock) -> None:
    question, _ = await _ask(runtime, PayloadKind.CONTAINER)
    stored.side_effect = RuntimeError("down")
    click = admin_interaction()

    await _buttons(question)[0].callback(click)

    click.response.send_message.assert_awaited_once_with(translate(GERMAN, "global_chat.design.failed"), ephemeral=True)
    assert runtime.registry.get(1).design is MessageDesign.CLASSIC


async def test_yes_after_the_server_left_stores_nothing(runtime: Any, stored: AsyncMock) -> None:
    question, _ = await _ask(runtime, PayloadKind.CONTAINER)
    runtime.registry.remove(1)
    click = admin_interaction()

    await _buttons(question)[0].callback(click)

    stored.assert_not_awaited()
    click.response.edit_message.assert_awaited_once_with(
        content=translate(GERMAN, "global_chat.design.not_connected"), view=None
    )


async def test_keep_editing_opens_the_builder_with_what_was_built(runtime: Any, stored: AsyncMock) -> None:
    question, _ = await _ask(runtime, PayloadKind.CONTAINER)
    click = admin_interaction()
    click.response.is_done = MagicMock(return_value=True)

    await _buttons(question)[1].callback(click)

    click.response.edit_message.assert_awaited_once_with(content=_text("editing"), view=None)
    sent = last_await(click.followup.send)
    assert isinstance(sent.kwargs["view"], MainView) and sent.kwargs["wait"] is True
    stored.assert_not_awaited()


async def test_no_leaves_the_design_as_it_is(runtime: Any, stored: AsyncMock) -> None:
    question, _ = await _ask(runtime, PayloadKind.EMBED)
    click = admin_interaction()

    await _buttons(question)[2].callback(click)

    stored.assert_not_awaited()
    click.response.edit_message.assert_awaited_once_with(
        content=translate(GERMAN, "global_chat.design.cancelled"), view=None
    )


async def test_the_builder_that_was_handed_over_leaves_when_asked(runtime: Any) -> None:
    interaction = admin_interaction()
    await module.open_design_builder(interaction, GERMAN, GERMAN, PayloadKind.CONTAINER)
    hand_over = last_await(interaction.response.send_message).kwargs["view"].session.hand_over
    leave = admin_interaction()

    await hand_over.on_back(leave)

    leave.delete_original_response.assert_awaited_once_with()
    connect(runtime, 1, 10, language=GERMAN)
    problem = await hand_over.on_set(admin_interaction(), MessagePayload("", PayloadKind.CONTAINER, None, []))
    assert problem is not None


def test_picture_placeholders_are_replaced_only_in_a_builder_that_takes_them() -> None:
    nothing = HandOver("a", "b", AsyncMock(), AsyncMock())
    ours = HandOver("a", "b", AsyncMock(), AsyncMock(), STAND_INS)

    assert with_stand_ins(None, "{user.avatar}") == "{user.avatar}"
    assert with_stand_ins(nothing, "{user.avatar}") == "{user.avatar}"
    assert with_stand_ins(ours, " {server.icon} \nhttps://a.example/x.png") == (
        f"{STAND_INS['{server.icon}']}\nhttps://a.example/x.png"
    )

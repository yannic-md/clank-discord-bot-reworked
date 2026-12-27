import logging
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord.app_commands import Command
from discord.ui import Button

from core.db.repositories.global_chat.message_repository import MessageRecord
from core.enums.global_chat import MessageDesign, MessageStatus, MessageType
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.common.ids import utc_now
from features.global_chat.delivery.jobs import DeliveryAction, DeliveryJob
from features.global_chat.delivery.outgoing import OutgoingMessage
from features.global_chat.entrypoints.commands import custom_design as command_module
from features.global_chat.entrypoints.commands.cog import GlobalChatCommands
from features.global_chat.message_flow import pipeline as pipeline_module
from features.misc.builder.interactive.models import PayloadKind
from tests.global_chat.command_support import admin_interaction, patch_commands
from tests.global_chat.flow_support import World, shown_text
from tests.global_chat.queue_support import last_await, settle

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


def _embed(mark: str) -> CustomTemplate:
    """A template of the embed builder that can be told apart by `mark`."""
    embed: dict[str, object] = {
        "title": f"{mark} {{user.name}}",
        "description": "{message}\n{sent_by} · {server.name} · {server}",
        "thumbnail": {"url": "{user.avatar}"},
    }
    return CustomTemplate.of(PayloadKind.EMBED, "", [embed])


def _container(mark: str) -> CustomTemplate:
    """A template of the container builder that can be told apart by `mark`."""
    text: dict[str, object] = {
        "kind": "text_display",
        "content": f"{mark} {{user.name}}\n{{message}}\n{{sent_by}} · {{server.name}} · {{server}}",
        "thumbnail_url": "{user.avatar}",
    }
    return CustomTemplate.of(PayloadKind.CONTAINER, "", [text])


def _designs(jobs: dict[int, DeliveryJob]) -> dict[int, MessageDesign | None]:
    return {guild_id: cast(OutgoingMessage, job.payload).design for guild_id, job in jobs.items()}


#
#                                       SENDING
#


async def test_every_server_gets_the_message_in_the_design_it_chose_for_its_language(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("EMBED-ONE"))
    world.server(2, GERMAN, de=_container("BOX-TWO"), en=_embed("ENGLISH-TWO"))
    world.server(3, ENGLISH, MessageDesign.CLASSIC, en=_embed("UNUSED-THREE"))
    world.server(4, GERMAN, en=_embed("ENGLISH-FOUR"))  # (nothing for German yet)

    jobs = await world.say("a message for everybody")

    assert _designs(jobs) == {
        1: MessageDesign.CUSTOM_EMBED,
        2: MessageDesign.CUSTOM_CONTAINER,
        3: MessageDesign.CLASSIC,
        4: MessageDesign.CONTAINER,
    }
    marks = {guild_id: shown_text(job.payload) for guild_id, job in jobs.items()}
    assert "EMBED-ONE Alice" in marks[1] and "BOX-TWO Alice" in marks[2]
    assert "UNUSED" not in marks[3] and "ENGLISH-FOUR" not in marks[4]
    assert all("a message for everybody" in shown for shown in marks.values())
    stored = {copy.guild_id: copy.design for copy in await world.runtime.store.deliveries_of(world.last_message_id())}
    assert stored == _designs(jobs)  # what an edit later goes by


async def test_servers_with_the_same_template_share_one_message_and_the_others_get_their_own(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("SAME"))
    world.server(2, ENGLISH, en=_embed("SAME"))
    world.server(3, ENGLISH, en=_embed("OTHER"))
    world.server(4, GERMAN, de=_embed("SAME"))  # (the same template in another language is another message)

    jobs = await world.say()

    assert jobs[1].payload is jobs[2].payload
    assert jobs[3].payload is not jobs[1].payload and jobs[4].payload is not jobs[1].payload
    assert "OTHER" in shown_text(jobs[3].payload) and "Nachricht gesendet von" in shown_text(jobs[4].payload)


@pytest.mark.parametrize(
    "data",
    [
        [{"kind": "text_display", "content": "x" * 2500}, {"kind": "text_display", "content": "x" * 2500}],
        [{"kind": "a kind there is not"}],
        [{"kind": "text_display", "content": "{links}"}],
    ],
    ids=["too long", "broken", "nothing to show"],
)
async def test_a_template_a_message_cannot_be_shown_in_gives_way_on_its_server_only(
    world: World, data: list[dict[str, object]], caplog: pytest.LogCaptureFixture
) -> None:
    world.server(1, ENGLISH, en=CustomTemplate.of(PayloadKind.CONTAINER, "", data))
    world.server(2, ENGLISH, en=_container("FINE"))

    with caplog.at_level(logging.WARNING, logger="discord"):
        jobs = await world.say("still arrives")

    assert _designs(jobs) == {1: MessageDesign.CONTAINER, 2: MessageDesign.CUSTOM_CONTAINER}
    assert "still arrives" in shown_text(jobs[1].payload) and "FINE" in shown_text(jobs[2].payload)
    assert "custom design" in caplog.text


async def test_the_language_of_a_server_decides_which_of_its_templates_is_used(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("ENGLISH"), de=_container("GERMAN"))

    english = await world.say("one")
    world.runtime.registry.set_language(1, GERMAN)
    german = await world.say("two")

    assert "ENGLISH" in shown_text(english[1].payload) and _designs(english)[1] is MessageDesign.CUSTOM_EMBED
    assert "GERMAN" in shown_text(german[1].payload) and _designs(german)[1] is MessageDesign.CUSTOM_CONTAINER


#
#                                       CHANGING
#


async def test_an_edit_reaches_every_copy_in_the_template_the_server_has_now(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("BEFORE"))
    world.server(2, GERMAN, de=_container("BOX"))
    await world.say("the first text")
    world.runtime.registry.set_custom_design(1, ENGLISH, _embed("AFTER"))

    jobs = await world.change("edit_own", "the second text")

    assert {job.action for job in jobs.values()} == {DeliveryAction.EDIT}
    assert all(job.copy_id is not None for job in jobs.values())
    assert "AFTER" in shown_text(jobs[1].payload) and "the second text" in shown_text(jobs[1].payload)
    assert "BOX" in shown_text(jobs[2].payload) and "the second text" in shown_text(jobs[2].payload)
    assert "the first text" not in shown_text(jobs[1].payload) + shown_text(jobs[2].payload)


async def test_a_copy_keeps_its_own_design_after_the_server_chose_a_built_in_one(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("MINE"))
    await world.say()
    world.runtime.registry.set_design(1, MessageDesign.CONTAINER)

    jobs = await world.change("edit_own", "edited")

    assert _designs(jobs)[1] is MessageDesign.CUSTOM_EMBED and "MINE" in shown_text(jobs[1].payload)


@pytest.mark.parametrize(
    ("first", "then", "fallback"),
    [
        (_embed("A"), _container("B"), MessageDesign.CLASSIC),
        (_container("A"), _embed("B"), MessageDesign.CONTAINER),
    ],
    ids=["embeds stay embeds", "components stay components"],
)
async def test_a_copy_keeps_its_kind_of_message_when_the_template_changes_the_builder(
    world: World, first: CustomTemplate, then: CustomTemplate, fallback: MessageDesign
) -> None:
    world.server(1, ENGLISH, en=first)
    await world.say()
    world.runtime.registry.set_custom_design(1, ENGLISH, then)

    jobs = await world.change("edit_own", "edited")

    assert _designs(jobs)[1] is fallback and "edited" in shown_text(jobs[1].payload)


async def test_a_copy_from_before_the_server_built_its_design_stays_as_it_was(world: World) -> None:
    world.server(1, ENGLISH, MessageDesign.CLASSIC)
    await world.say()
    world.runtime.registry.set_custom_design(1, ENGLISH, _embed("NEW"))

    edited = await world.change("edit_own", "edited")
    after = await world.say("a new one")

    assert _designs(edited)[1] is MessageDesign.CLASSIC and "NEW" not in shown_text(edited[1].payload)
    assert "NEW" in shown_text(after[1].payload)


async def test_a_message_is_deleted_on_the_servers_with_their_own_designs(world: World) -> None:
    world.server(1, ENGLISH, en=_embed("ONE"))
    world.server(2, GERMAN, de=_container("TWO"))
    sent = await world.say()

    jobs = await world.change("delete_own")

    assert {job.action for job in jobs.values()} == {DeliveryAction.DELETE} and set(jobs) == set(sent)


# noinspection PyUnresolvedReferences
async def test_a_message_that_was_not_finished_is_sent_on_in_the_templates(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.server(1, ENGLISH, en=_embed("ONE"))
    world.server(2, GERMAN, de=_container("TWO"))
    record = MessageRecord(100, MessageType.USER, 5, 1, 10, 777, "from before", None, None, MessageStatus.PENDING, utc_now())
    monkeypatch.setattr(pipeline_module, "pending_messages", AsyncMock(return_value=[record]))
    monkeypatch.setattr(pipeline_module, "get_deliveries", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline_module, "set_messages_status", AsyncMock())
    world.client.get_channel.return_value = None

    assert await world.pipeline.resume_pending() == 1
    await settle(60)

    jobs = {job.guild_id: job for job in world.sender.delivered}
    assert _designs(jobs) == {1: MessageDesign.CUSTOM_EMBED, 2: MessageDesign.CUSTOM_CONTAINER}
    assert all("from before" in shown_text(job.payload) for job in jobs.values())


#
#                                       FROM THE COMMAND TO THE COPIES
#


def _button(view: Any, label: str) -> Button[Any]:
    return next(item for item in view.walk_children() if isinstance(item, Button) and item.label == label)


@pytest.mark.parametrize("language", list(SupportedLanguage))
@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
async def test_what_an_admin_builds_is_what_the_server_is_sent(
    world: World, monkeypatch: pytest.MonkeyPatch, kind: PayloadKind, language: SupportedLanguage
) -> None:
    world.server(1, language, MessageDesign.CONTAINER)
    patch_commands(monkeypatch, "get_runtime", lambda: world.runtime)
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    monkeypatch.setattr(command_module, "get_runtime", lambda: world.runtime)
    monkeypatch.setattr(command_module, "get_language", AsyncMock(return_value=GERMAN))
    monkeypatch.setattr(command_module, "set_guild_custom_design", stored := AsyncMock())

    # /global-chat design -> "custom": the window, then the builder
    asked = admin_interaction()
    command = cast("Command[Any, ..., Any]", cast(object, GlobalChatCommands.choose_design))
    await command.callback(GlobalChatCommands(MagicMock()), asked, "custom")  # type: ignore[arg-type]
    modal = last_await(asked.response.send_modal).args[0]
    modal.language_input._values = [language.value]
    modal.how_input._value = kind.value
    opened = admin_interaction()
    await modal.on_submit(opened)
    builder: Any = last_await(opened.response.send_message).kwargs["view"]

    # the admin adds a word of their own and hands the design over
    if kind is PayloadKind.EMBED:
        builder.session.embeds[0].title = f"{builder.session.embeds[0].title} OWN WORD"
    else:
        builder.session.components[0].children[-1].content += "\nOWN WORD"
    handed_over = admin_interaction()
    await _button(builder, translate(GERMAN, "global_chat.design.custom.set")).callback(handed_over)
    question: Any = handed_over.followup.send.await_args_list[-1].kwargs["view"]
    await _button(question, translate(GERMAN, "global_chat.design.custom.apply")).callback(admin_interaction())

    jobs = await world.say("the first message in it")

    stored.assert_awaited_once()
    assert stored.await_args is not None
    _, design, stored_language, template = stored.await_args.args
    assert stored_language is language and "OWN WORD" in str(template)
    assert _designs(jobs)[1] is design
    shown = shown_text(jobs[1].payload)
    assert "OWN WORD" in shown and "the first message in it" in shown and "`alice`" in shown.replace("\\", "")
    assert "{" not in shown

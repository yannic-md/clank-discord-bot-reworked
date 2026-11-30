from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.db.repositories.container_builder import container_template_repository
from core.db.repositories.embed_builder import embed_template_repository
from features.misc.builder.interactive.editor.modals import MessageContentModal
from features.misc.builder.interactive.editor.screens import action_editors
from features.misc.builder.interactive.models import Action, ActionType, PayloadKind
from features.misc.builder.interactive.outgoing import templates
from features.misc.builder.interactive.outgoing.templates import load_template_choices
from tests.interactive.screen_support import button_item, click_button

OWNER = 42


def _embed_record(name: str, *, embeds: list[dict[str, object]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(name=name, icon="👋", content="Hello", embeds_data=[{"title": "x"}] if embeds is None else embeds)


def _container_record(name: str, *, components: list[dict[str, object]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        icon="📜",
        components_data=[{"kind": "text_display", "content": "x"}] if components is None else components,
    )


@pytest.fixture
def repositories(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The saved templates of the user: two embed templates and two container templates."""
    embed = AsyncMock(return_value=[_embed_record("Welcome"), _embed_record("Empty", embeds=[])])
    container = AsyncMock(return_value=[_container_record("Rules"), _container_record("Empty", components=[])])
    monkeypatch.setattr(embed_template_repository, "list_user_templates", embed)
    monkeypatch.setattr(container_template_repository, "list_user_templates", container)
    return SimpleNamespace(embed=embed, container=container)


async def test_the_embed_builder_offers_embed_templates_only(repositories: SimpleNamespace) -> None:
    choices = await load_template_choices(OWNER, PayloadKind.EMBED)

    assert [choice.name for choice in choices.embed] == ["Welcome"]  # one without embeds has nothing to send
    assert choices.container == []
    repositories.embed.assert_awaited_once_with(OWNER)
    repositories.container.assert_not_awaited()


async def test_the_container_builder_offers_container_templates_only(repositories: SimpleNamespace) -> None:
    choices = await load_template_choices(OWNER, PayloadKind.CONTAINER)

    assert [choice.name for choice in choices.container] == ["Rules"]
    assert choices.embed == []
    repositories.container.assert_awaited_once_with(OWNER)
    repositories.embed.assert_not_awaited()


async def test_a_plain_text_has_no_templates_to_choose_from(repositories: SimpleNamespace) -> None:
    choices = await load_template_choices(OWNER, PayloadKind.TEXT)

    assert choices.embed == [] and choices.container == []
    repositories.embed.assert_not_awaited()
    repositories.container.assert_not_awaited()


async def test_the_message_modal_of_each_builder_has_a_dropdown_for_its_own_templates_only(
    screens: SimpleNamespace, repositories: SimpleNamespace
) -> None:
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY))

    opened = await click_button(view, "Edit message")

    modal = opened.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, MessageContentModal)
    if screens.name == "embed":
        assert modal.embed_input is not None and modal.container_input is None
        assert [option.value for option in modal.embed_input.options] == ["Welcome"]
    else:
        assert modal.container_input is not None and modal.embed_input is None
        assert [option.value for option in modal.container_input.options] == ["Rules"]


async def test_the_screen_asks_for_the_kind_of_template_its_builder_makes(
    screens: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    load = AsyncMock(return_value=templates.TemplateChoices())
    # noinspection PyUnresolvedReferences
    monkeypatch.setattr(action_editors, "load_template_choices", load)
    button = button_item(screens)
    view = screens.views.MessageActionView(screens.session, button.id, action=Action(ActionType.REPLY))

    opened = await click_button(view, "Edit message")

    expected = PayloadKind.EMBED if screens.name == "embed" else PayloadKind.CONTAINER
    load.assert_awaited_once_with(opened.user.id, expected)

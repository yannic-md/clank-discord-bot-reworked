from unittest.mock import MagicMock

import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import MAX_USER_COMPONENTS, ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import (
    UNPLACE_VALUE,
    delete_item,
    describe_placement,
    find_placement,
    place_item,
    placed_item_ids,
    placement_options,
    remove_interactive_items,
)
from features.misc.builder.container.util.tree import node_cost, remaining_budget
from features.misc.builder.interactive.draft import DraftKind, ItemDraft


def _session() -> ContainerBuilderSession:
    session = ContainerBuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=SupportedLanguage.ENGLISH,
    )
    session.webhook.username = None
    return session


def _button(session: ContainerBuilderSession, label: str = "Go", *, link: bool = False) -> ItemDraft:
    if link:
        return session.library.new_draft(DraftKind.LINK, label=label, url="https://example.com")
    return session.library.new_draft(DraftKind.BUTTON, label=label)


def _container(session: ContainerBuilderSession) -> ComponentNode:
    container = ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER)
    session.components.append(container)
    return container


def test_a_new_row_costs_the_row_and_the_button() -> None:
    session = _session()
    before = remaining_budget(session)
    button = _button(session)

    assert place_item(session, button, "new_row:root") is None

    row = session.components[-1]
    assert row.kind is ComponentKind.ACTION_ROW and row.item_ids == [button.id]
    assert node_cost(row) == 2
    assert remaining_budget(session) == before - 2


def test_buttons_fill_a_row_up_to_five() -> None:
    session = _session()
    first = _button(session)
    place_item(session, first, "new_row:root")
    row = session.components[-1]

    for _ in range(4):
        assert place_item(session, _button(session), f"row:{row.id}") is None

    extra = _button(session)
    assert place_item(session, extra, f"row:{row.id}") is not None
    assert len(row.item_ids) == 5
    assert find_placement(session, extra.id) is None


def test_a_row_inside_a_container_is_described_with_its_container() -> None:
    session = _session()
    container = _container(session)
    button = _button(session)

    assert place_item(session, button, f"new_row:{container.id}") is None

    assert container.children[0].kind is ComponentKind.ACTION_ROW
    assert describe_placement(session, button.id) == "In container 1 - row 1"


def test_a_button_next_to_a_text_turns_it_into_a_section() -> None:
    session = _session()
    text = session.components[0]
    button = _button(session, link=True)

    assert place_item(session, button, f"text:{text.id}") is None

    assert text.accessory_item_id == button.id
    assert text.has_accessory and not text.has_thumbnail
    assert node_cost(text) == 3


def test_a_text_with_a_thumbnail_cannot_take_a_button() -> None:
    session = _session()
    text = session.components[0]
    text.thumbnail_url = "https://example.com/a.png"
    button = _button(session)

    assert place_item(session, button, f"text:{text.id}") is not None
    assert text.accessory_item_id is None
    assert all(not option.value.startswith("text:") for option in placement_options(session, button))


def test_moving_a_button_leaves_no_empty_row_behind() -> None:
    session = _session()
    container = _container(session)
    button = _button(session)
    place_item(session, button, "new_row:root")
    assert placed_item_ids(session.components) == [button.id]

    assert place_item(session, button, f"new_row:{container.id}") is None

    rows = [node for node in session.components if node.kind is ComponentKind.ACTION_ROW]
    assert rows == []
    assert describe_placement(session, button.id) == "In container 1 - row 1"


def test_unplacing_removes_the_empty_row_but_keeps_the_button_defined() -> None:
    session = _session()
    button = _button(session)
    place_item(session, button, "new_row:root")

    assert place_item(session, button, UNPLACE_VALUE) is None

    assert not any(node.kind is ComponentKind.ACTION_ROW for node in session.components)
    assert session.library.get(button.id) is button


def test_deleting_a_button_removes_it_from_the_message_too() -> None:
    session = _session()
    kept, deleted = _button(session, "keep"), _button(session, "delete")
    place_item(session, kept, "new_row:root")
    row = session.components[-1]
    place_item(session, deleted, f"row:{row.id}")

    delete_item(session, deleted.id)

    assert row.item_ids == [kept.id]
    assert session.library.get(deleted.id) is None


def test_a_failed_placement_leaves_the_layout_untouched() -> None:
    session = _session()
    button = _button(session)
    place_item(session, button, "new_row:root")
    snapshot = [(node.id, list(node.item_ids)) for node in session.components]

    assert place_item(session, button, "text:99999") is not None

    assert [(node.id, list(node.item_ids)) for node in session.components] == snapshot
    assert find_placement(session, button.id) is not None


def test_nothing_is_placed_when_the_budget_is_used_up() -> None:
    session = _session()
    for _ in range(MAX_USER_COMPONENTS):
        session.components.append(ComponentNode(id=session.new_id(), kind=ComponentKind.SEPARATOR))
        if remaining_budget(session) <= 0:
            break
    button = _button(session)

    assert place_item(session, button, "new_row:root") is not None
    assert placement_options(session, button) == []


def test_interactive_buttons_are_refused_while_a_webhook_sender_is_set() -> None:
    session = _session()
    session.webhook.username = "Clank"
    interactive, link = _button(session), _button(session, link=True)

    assert place_item(session, interactive, "new_row:root") is not None
    assert place_item(session, link, "new_row:root") is None


def test_removing_interactive_buttons_keeps_the_link_buttons() -> None:
    session = _session()
    interactive, link = _button(session), _button(session, link=True)
    place_item(session, interactive, "new_row:root")
    row = session.components[-1]
    place_item(session, link, f"row:{row.id}")

    assert remove_interactive_items(session) == 1

    assert row.item_ids == [link.id]
    assert [draft.id for draft in session.library.ordered()] == [link.id]


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_every_placement_option_is_a_valid_dropdown_entry(language: SupportedLanguage) -> None:
    session = _session()
    session.language = language
    _container(session)
    button = _button(session)
    other = _button(session)
    place_item(session, other, "new_row:root")
    place_item(session, button, "new_row:root")

    for option in placement_options(session, button):
        assert option.label and len(option.label) <= 100
        assert not option.description or len(option.description) <= 100

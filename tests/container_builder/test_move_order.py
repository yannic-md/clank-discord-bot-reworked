from discord.ui import Button, Select

from features.misc.builder.container.models import ComponentKind, ComponentNode
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.translations import t, ts
from features.misc.builder.container.views.component_list import ComponentKindListView
from features.misc.builder.container.views.gui import MainView, MessageContentView
from features.misc.builder.container.views.move import MoveView
from features.misc.builder.container.views.order import ComponentOrderView
from tests.interactive.screen_support import (
    LANGUAGE,
    AnyView,
    children_of,
    choose_value,
    click_button,
    find_button,
    shown_view,
    view_text,
)


def _text(session: ContainerBuilderSession, content: str) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=ComponentKind.TEXT_DISPLAY, content=content)


def _box(session: ContainerBuilderSession, *children: ComponentNode) -> ComponentNode:
    return ComponentNode(id=session.new_id(), kind=ComponentKind.CONTAINER, children=list(children))


def _button(view: AnyView, label: str) -> Button:
    return find_button(view, label)


# ------------------------------------------------------------------ moving


def _moving(session: ContainerBuilderSession) -> tuple[ComponentNode, ComponentNode, ComponentNode]:
    """A text in the message, and two containers - the second one holding a text."""
    top = _text(session, "Top")
    first, inner = _box(session), _text(session, "Inner")
    second = _box(session, inner)
    session.components[:] = [top, first, second]
    return top, first, second


async def test_the_move_screen_leads_back_to_the_list_the_component_was_opened_from(
    session: ContainerBuilderSession,
) -> None:
    _, _, second = _moving(session)
    inner = second.children[0]

    interaction = await click_button(MoveView(session, node_id=inner.id), ts(LANGUAGE, "buttons.back"))

    shown = shown_view(interaction)
    assert (
        isinstance(shown, ComponentKindListView)
        and shown.kind is ComponentKind.TEXT_DISPLAY
        and shown.parent_id == second.id
    )


async def test_a_component_is_moved_into_the_container_that_is_chosen(session: ContainerBuilderSession) -> None:
    top, first, _ = _moving(session)
    (select,) = children_of(MoveView(session, node_id=top.id), Select)

    interaction = await choose_value(select, str(first.id))

    assert top in first.children and top not in session.components
    assert session.active_selection[(first.id, ComponentKind.TEXT_DISPLAY)] == top.id
    shown = shown_view(interaction)
    assert isinstance(shown, ComponentKindListView) and shown.parent_id == first.id


async def test_a_component_is_moved_out_of_its_container_to_the_message(session: ContainerBuilderSession) -> None:
    _, _, second = _moving(session)
    inner = second.children[0]
    (select,) = children_of(MoveView(session, node_id=inner.id), Select)

    interaction = await choose_value(select, "root")

    assert inner in session.components and second.children == []
    assert shown_view(interaction).parent_id is None


async def test_a_container_that_is_gone_or_no_container_cannot_take_the_component(session: ContainerBuilderSession) -> None:
    top, _, _ = _moving(session)
    (select,) = children_of(MoveView(session, node_id=top.id), Select)

    for target in ("404", str(top.id)):
        interaction = await choose_value(select, target)

        assert isinstance(shown_view(interaction), MoveView)
        assert t(LANGUAGE, "errors.move_target_gone") in view_text(shown_view(interaction))
    assert top in session.components


async def test_without_a_place_to_move_to_nothing_can_be_chosen(session: ContainerBuilderSession) -> None:
    session.components[:] = [_text(session, "Alone")]
    view = MoveView(session, node_id=session.components[0].id)
    (select,) = children_of(view, Select)

    interaction = await choose_value(select, "__none__")

    assert select.disabled is True and select.placeholder == t(LANGUAGE, "placeholders.move_target_empty")
    interaction.response.edit_message.assert_not_awaited()


def test_the_move_screen_can_show_an_error(session: ContainerBuilderSession) -> None:
    top, _, _ = _moving(session)

    assert "Oops" in view_text(MoveView(session, node_id=top.id, error="Oops"))


# ------------------------------------------------------------------ the order


def _ordering(session: ContainerBuilderSession) -> list[ComponentNode]:
    nodes = [_text(session, "A"), _text(session, "B"), _text(session, "C")]
    session.components[:] = nodes
    return nodes


def _order_view(session: ContainerBuilderSession, **kwargs: object) -> ComponentOrderView:
    return ComponentOrderView(session, parent_id=None, **kwargs)  # type: ignore[arg-type]


def test_an_empty_list_has_nothing_to_order(session: ContainerBuilderSession) -> None:
    session.components.clear()
    view = _order_view(session)
    (select,) = children_of(view, Select)

    assert select.disabled is True and select.placeholder == t(LANGUAGE, "placeholders.components_empty")
    assert _button(view, ts(LANGUAGE, "buttons.up")).disabled and _button(view, ts(LANGUAGE, "buttons.down")).disabled


async def test_choosing_in_an_empty_list_changes_nothing(session: ContainerBuilderSession) -> None:
    session.components.clear()
    (select,) = children_of(_order_view(session), Select)

    interaction = await choose_value(select, "__none__")

    interaction.response.edit_message.assert_not_awaited()


def test_the_first_component_cannot_go_up_and_the_last_cannot_go_down(session: ContainerBuilderSession) -> None:
    nodes = _ordering(session)
    up, down = ts(LANGUAGE, "buttons.up"), ts(LANGUAGE, "buttons.down")

    first = _order_view(session)
    assert (_button(first, up).disabled, _button(first, down).disabled) == (True, False)

    session.active_selection[(None, None)] = nodes[2].id
    last = _order_view(session)
    assert (_button(last, up).disabled, _button(last, down).disabled) == (False, True)


async def test_a_component_goes_up_and_down(session: ContainerBuilderSession) -> None:
    a, b, c = _ordering(session)
    session.active_selection[(None, None)] = b.id

    await click_button(_order_view(session), ts(LANGUAGE, "buttons.up"))
    assert session.components == [b, a, c]

    await click_button(_order_view(session), ts(LANGUAGE, "buttons.down"))
    await click_button(_order_view(session), ts(LANGUAGE, "buttons.down"))
    assert session.components == [a, c, b]


async def test_another_component_is_chosen_to_be_moved(session: ContainerBuilderSession) -> None:
    a, b, c = _ordering(session)
    (select,) = children_of(_order_view(session), Select)

    interaction = await choose_value(select, str(c.id))

    assert session.active_selection[(None, None)] == c.id and isinstance(shown_view(interaction), ComponentOrderView)


async def test_a_container_is_ordered_among_its_own_children(session: ContainerBuilderSession) -> None:
    first, second = _text(session, "1"), _text(session, "2")
    box = _box(session, first, second)
    session.components[:] = [box]
    session.active_selection[(box.id, None)] = second.id

    await click_button(ComponentOrderView(session, parent_id=box.id), ts(LANGUAGE, "buttons.up"))

    assert box.children == [second, first]


async def test_the_content_of_the_message_is_ordered_without_its_containers(session: ContainerBuilderSession) -> None:
    a, b = _text(session, "A"), _text(session, "B")
    box = _box(session)
    session.components[:] = [a, box, b]
    session.active_selection[(None, None)] = b.id

    view = _order_view(session, content_only=True)
    (select,) = children_of(view, Select)
    assert [option.value for option in select.options] == [str(a.id), str(b.id)]  # no container among them

    await click_button(view, ts(LANGUAGE, "buttons.up"))

    assert session.components == [b, box, a]  # moved in the real, mixed list


async def test_back_leads_to_the_screen_the_order_was_opened_from(session: ContainerBuilderSession) -> None:
    _ordering(session)
    box = _box(session)
    session.components.append(box)
    back = ts(LANGUAGE, "buttons.back")

    assert isinstance(shown_view(await click_button(_order_view(session), back)), MainView)
    assert isinstance(shown_view(await click_button(_order_view(session, content_only=True), back)), MessageContentView)
    in_container = shown_view(await click_button(ComponentOrderView(session, parent_id=box.id), back))
    assert isinstance(in_container, ComponentKindListView) and in_container.kind is ComponentKind.CONTAINER


def test_the_order_screen_can_show_an_error(session: ContainerBuilderSession) -> None:
    assert "Oops" in view_text(ComponentOrderView(session, parent_id=None, error="Oops"))

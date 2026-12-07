from typing import Any

from discord import ButtonStyle, SelectOption
from discord.ui import ActionRow, Button, Container, LayoutView, Select, Separator, TextDisplay, UserSelect

from core.discord_api.limits import (
    BUTTON_SIZE_OVERHEAD,
    COMPONENT_SIZE_OVERHEAD,
    MESSAGE_SIZE_OVERHEAD,
    SELECT_OPTION_SIZE_OVERHEAD,
    SELECT_SIZE_OVERHEAD,
)
from features.misc.builder.library.ui.size import (
    PLACEHOLDER_SIZE_OVERHEAD,
    item_size,
    items_size,
    option_size,
    select_size,
    view_size,
)


def _option(label: str = "name", description: str | None = "text", value: str = "e:1") -> SelectOption:
    return SelectOption(label=label, description=description, value=value, emoji="📝")


def test_an_option_counts_its_label_description_and_value_and_what_comes_with_them() -> None:
    assert option_size(_option()) == 4 + 4 + 3 + SELECT_OPTION_SIZE_OVERHEAD
    assert option_size(_option(description=None)) == 4 + 0 + 3 + SELECT_OPTION_SIZE_OVERHEAD


def test_a_dropdown_counts_its_options_and_its_placeholder() -> None:
    options = [_option(), _option("other")]

    assert select_size(options) == SELECT_SIZE_OVERHEAD + sum(option_size(option) for option in options)
    assert select_size(options, "pick") == select_size(options) + 4 + PLACEHOLDER_SIZE_OVERHEAD
    assert select_size([], "") == SELECT_SIZE_OVERHEAD  # no placeholder, nothing more


def test_every_kind_of_component_counts_what_it_holds() -> None:
    assert item_size(TextDisplay("hello")) == 5
    assert item_size(Button(label="Save", style=ButtonStyle.green)) == 4 + BUTTON_SIZE_OVERHEAD
    assert item_size(Button(emoji="⭐")) == BUTTON_SIZE_OVERHEAD  # without a label
    assert item_size(Select(options=[_option()], placeholder="p")) == select_size([_option()], "p")
    assert item_size(Separator()) == COMPONENT_SIZE_OVERHEAD
    assert item_size(UserSelect()) == COMPONENT_SIZE_OVERHEAD  # nothing is known of what it holds


def test_what_is_inside_of_a_container_or_a_row_is_counted_with_it() -> None:
    container: Container[Any] = Container(TextDisplay("x" * 100), ActionRow(Button(label="Go")))

    # the message, the container, the text, the row and the button
    assert items_size([container]) == MESSAGE_SIZE_OVERHEAD + COMPONENT_SIZE_OVERHEAD * 2 + 100 + 2 + BUTTON_SIZE_OVERHEAD


def test_a_message_of_nothing_counts_what_a_message_counts() -> None:
    assert items_size([]) == MESSAGE_SIZE_OVERHEAD


def test_a_view_counts_what_its_components_do() -> None:
    view = LayoutView()
    view.add_item(TextDisplay("x" * 40))
    view.add_item(ActionRow(Button(label="Go")))

    assert view_size(view) == items_size(view.children)
    assert view_size(view) == MESSAGE_SIZE_OVERHEAD + 40 + COMPONENT_SIZE_OVERHEAD + len("Go") + BUTTON_SIZE_OVERHEAD

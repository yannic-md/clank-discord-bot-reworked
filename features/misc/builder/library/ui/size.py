from collections.abc import Iterable, Iterator
from typing import Any

from discord import SelectOption
from discord.ui import ActionRow, Button, Container, Item, Label, Section, Select, TextDisplay

from core.discord_api.limits import (
    BUTTON_SIZE_OVERHEAD,
    COMPONENT_SIZE_OVERHEAD,
    MESSAGE_SIZE_OVERHEAD,
    SELECT_OPTION_SIZE_OVERHEAD,
    SELECT_SIZE_OVERHEAD,
)
from features.misc.builder.session import AnyView

PLACEHOLDER_SIZE_OVERHEAD: int = 10
"""What a placeholder counts more than its length."""


def option_size(option: SelectOption) -> int:
    """What one option of a dropdown counts - as much as an option with an emoji, the worst case."""
    return len(option.label) + len(option.description or "") + len(option.value) + SELECT_OPTION_SIZE_OVERHEAD


def select_size(options: Iterable[SelectOption], placeholder: str | None = None) -> int:
    """What a dropdown with these options counts."""
    placeholder_size = len(placeholder) + PLACEHOLDER_SIZE_OVERHEAD if placeholder else 0
    return SELECT_SIZE_OVERHEAD + placeholder_size + sum(option_size(option) for option in options)


def item_size(item: Item[Any]) -> int:
    """What one component counts, without what is in it (the children of a container are counted by themselves)."""
    if isinstance(item, TextDisplay):
        return len(item.content)
    if isinstance(item, Button):
        return len(item.label or "") + BUTTON_SIZE_OVERHEAD
    if isinstance(item, Select):
        return select_size(item.options, item.placeholder)
    return COMPONENT_SIZE_OVERHEAD


_PARENTS = (Container, ActionRow, Section, Label)
"""The components that hold other components."""


def _walk(items: Iterable[Item[Any]]) -> Iterator[Item[Any]]:
    """The items and everything inside of them."""
    for item in items:
        yield item
        if isinstance(item, _PARENTS):
            yield from item.walk_children()


def items_size(items: Iterable[Item[Any]]) -> int:
    """What these components count, together with what is in them and the message they are sent in."""
    return MESSAGE_SIZE_OVERHEAD + sum(item_size(item) for item in _walk(items))


def view_size(view: AnyView) -> int:
    """What the components of a view count."""
    return items_size(view.children)

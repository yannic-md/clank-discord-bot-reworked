from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace

from features.misc.builder.interactive.models import (
    MESSAGE_ACTIONS,
    ROLE_ACTIONS,
    Action,
    ActionType,
    FormConfig,
    ItemConfig,
    ItemKind,
    SelectConfig,
)


@dataclass(frozen=True, slots=True)
class Possibilities:
    """What the bot can still do in a server, as far as the actions of its items depend on it."""

    roles: Mapping[int, bool]
    """The roles that exist, and whether the bot can hand each of them out. A role that is not listed is deleted."""
    channels: Mapping[int, bool]
    """The channels (and threads) that exist, and whether the bot can write in each. One that is not listed is gone
    - or not visible to the bot any more."""
    forms: Collection[int]
    """The ids of the forms that exist and can be opened."""
    unsure_channels: Collection[int] = ()
    """Channels that could not be asked for (Discord has trouble): what depends on them is left alone."""


@dataclass(slots=True)
class SortedOut:
    """What was taken from the actions of an item."""

    actions: int = 0
    """Actions that could not be carried out any more: they were dropped."""
    roles: int = 0
    """Roles of an action that do not exist any more: they were taken out of it, the rest of it was kept."""


@dataclass(slots=True)
class References:
    """What the actions of items refer to."""

    roles: set[int]
    channels: set[int]
    forms: set[int]


def possible_action(action: Action, facts: Possibilities, *, can_delete: bool) -> Action | None:
    """`action` as far as it can still be carried out, or `None` if nothing of it can.

    A role action is possible while the bot can hand out at least one of its roles; the roles that do not exist any
    more are taken out of it (nobody holds them, so that changes nothing). Roles that exist but that the bot cannot
    hand out are left in: they are skipped on a click, and come back to use if the bot gets above them again. A
    message action needs something to send, and one that writes in a channel a channel the bot can write in."""
    if action.type in ROLE_ACTIONS:
        existing = tuple(role_id for role_id in action.roles if role_id in facts.roles)
        if not any(facts.roles[role_id] for role_id in existing):
            return None
        return action if len(existing) == len(action.roles) else replace(action, roles=existing)

    if action.type in MESSAGE_ACTIONS and (action.payload is None or action.payload.is_empty):
        return None

    if action.type is ActionType.SEND_CHANNEL:
        channel_id = action.channel_id
        if channel_id is None:
            return None
        return action if channel_id in facts.unsure_channels or facts.channels.get(channel_id, False) else None

    if action.type is ActionType.OPEN_FORM:
        return action if action.form_id in facts.forms else None

    if action.type is ActionType.DELETE_MESSAGE:
        return action if can_delete else None

    return action  # a reply and a direct message need nothing of the server


def _rewrite(kind: str, data: dict[str, object], rewrite: Callable[[list[Action]], list[Action]]) -> dict[str, object]:
    """The stored config of an item, with every list of actions in it replaced by what `rewrite` makes of it - the
    actions of a button, of each option of a dropdown, of a form."""
    if kind == ItemKind.FORM.value:
        form = FormConfig.from_data(data)
        form.actions = rewrite(form.actions)
        return form.to_data()

    if kind == ItemKind.SELECT.value:
        select = SelectConfig.from_data(data)
        for option in select.options:
            option.config.actions = rewrite(option.config.actions)
        return select.to_data()

    config = ItemConfig.from_data(data)
    config.actions = rewrite(config.actions)
    return config.to_data()


def references(items: Collection[tuple[str, dict[str, object]]]) -> References:
    """Everything the actions of these items (kind and stored config of each) refer to."""
    found = References(roles=set(), channels=set(), forms=set())

    def note(actions: list[Action]) -> list[Action]:
        for action in actions:
            found.roles.update(action.roles if action.type in ROLE_ACTIONS else ())
            if action.type is ActionType.SEND_CHANNEL and action.channel_id is not None:
                found.channels.add(action.channel_id)
            if action.type is ActionType.OPEN_FORM and action.form_id is not None:
                found.forms.add(action.form_id)
        return actions

    for kind, data in items:
        _rewrite(kind, data, note)
    return found


def sort_out(
    kind: str, data: dict[str, object], facts: Possibilities, *, can_delete: bool = True
) -> tuple[dict[str, object], SortedOut] | None:
    """The stored config of an item without the actions that cannot be carried out any more - and what was taken -, or
    `None` if all of them still can. `can_delete` tells whether the bot can delete the message the item sits on."""
    taken = SortedOut()

    def keep_possible(actions: list[Action]) -> list[Action]:
        kept: list[Action] = []
        for action in actions:
            possible = possible_action(action, facts, can_delete=can_delete)
            if possible is None:
                taken.actions += 1
                continue
            taken.roles += len(action.roles) - len(possible.roles)
            kept.append(possible)
        return kept

    before = _rewrite(kind, data, lambda actions: actions)
    after = _rewrite(kind, data, keep_possible)
    return (after, taken) if after != before else None

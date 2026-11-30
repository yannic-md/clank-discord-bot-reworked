from unittest.mock import MagicMock

import discord
import pytest

from core.enums.language import SupportedLanguage
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import (
    MAX_ROWS,
    build_view,
    delete_item,
    describe_layout,
    describe_placement,
    import_rows,
    place_item,
    placement_options,
    remove_interactive_items,
    restore_rows,
    rows_to_data,
)
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.interactive import (
    InteractiveHubView,
    ItemActionsView,
    ItemConditionsView,
    PlacementView,
)
from features.misc.builder.embed.views.send import SendConfirmView, placed_drafts
from features.misc.builder.embed.views.webhook import WebhookConfirmView
from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.messages import screen
from features.misc.builder.interactive.models import Action, ActionType, Condition, ConditionType
from features.misc.builder.session import WebhookSender


def _session(language: SupportedLanguage = SupportedLanguage.ENGLISH) -> BuilderSession:
    return BuilderSession(
        guild_id=1,
        slashcmd_author_id=2,
        slashcmd_author=MagicMock(),
        slashcmd_channel=MagicMock(),
        language=language,
    )


def _button(session: BuilderSession, label: str = "Go", *, link: bool = False) -> ItemDraft:
    if link:
        return session.library.new_draft(DraftKind.LINK, label=label, url="https://example.com")
    return session.library.new_draft(DraftKind.BUTTON, label=label)


def _filled(language: SupportedLanguage = SupportedLanguage.ENGLISH) -> BuilderSession:
    session = _session(language)
    link = session.library.new_draft(DraftKind.LINK, label="Docs", emoji="📚", url="https://example.com/docs")
    gamer = session.library.new_draft(DraftKind.BUTTON, label="Gamer", emoji="🎮")
    gamer.config.actions.append(Action(ActionType.ROLE_TOGGLE, roles=(10, 11)))
    gamer.config.conditions.append(Condition(ConditionType.COOLDOWN, amount=5))
    session.library.new_draft(DraftKind.BUTTON, label="Later")
    assert place_item(session, link, "new_row") is None
    assert place_item(session, gamer, "row:0") is None
    session.active_item_id = gamer.id
    return session


def test_buttons_fill_rows_and_rows_are_limited() -> None:
    session = _session()
    first = _button(session)
    place_item(session, first, "new_row")
    for _ in range(4):
        assert place_item(session, _button(session), "row:0") is None

    overflow = _button(session)
    assert place_item(session, overflow, "row:0") is not None
    assert place_item(session, overflow, "row:7") is not None
    assert describe_placement(session, overflow.id) is None

    for _ in range(MAX_ROWS - 1):
        assert place_item(session, _button(session), "new_row") is None
    assert place_item(session, _button(session), "new_row") is not None
    assert len(session.button_rows) == MAX_ROWS


def test_moving_and_unplacing_leave_no_empty_rows() -> None:
    session = _session()
    a, b = _button(session, "a"), _button(session, "b")
    place_item(session, a, "new_row")
    place_item(session, b, "new_row")

    assert place_item(session, a, "row:1") is None
    assert session.button_rows == [[b.id, a.id]]

    assert place_item(session, a, "unplace") is None
    assert place_item(session, b, "unplace") is None
    assert session.button_rows == []
    assert session.library.get(a.id) is a


def test_moving_to_a_new_row_is_possible_when_all_rows_are_taken() -> None:
    session = _session()
    for number in range(MAX_ROWS):
        place_item(session, _button(session, str(number)), "new_row")
    lonely = session.library.get(session.button_rows[0][0])
    assert lonely is not None

    # Its own row disappears when it leaves, which frees a row for it.
    assert any(option.value == "new_row" for option in placement_options(session, lonely))
    assert place_item(session, lonely, "new_row") is None
    assert len(session.button_rows) == MAX_ROWS


def test_a_failed_placement_keeps_the_layout() -> None:
    session = _session()
    button = _button(session)
    place_item(session, button, "new_row")

    assert place_item(session, button, "row:9") is not None

    assert session.button_rows == [[button.id]]


def test_deleting_removes_the_button_from_its_row() -> None:
    session = _session()
    keep, drop = _button(session, "keep"), _button(session, "drop")
    place_item(session, keep, "new_row")
    place_item(session, drop, "row:0")

    delete_item(session, drop.id)

    assert session.button_rows == [[keep.id]]
    assert session.library.get(drop.id) is None


def test_interactive_buttons_are_refused_while_a_webhook_sender_is_set() -> None:
    session = _session()
    session.webhook.username = "Clank"
    interactive, link = _button(session), _button(session, link=True)

    assert place_item(session, interactive, "new_row") is not None
    assert place_item(session, link, "new_row") is None


def test_removing_interactive_buttons_keeps_links() -> None:
    session = _session()
    interactive, link = _button(session), _button(session, link=True)
    place_item(session, interactive, "new_row")
    place_item(session, link, "row:0")

    assert remove_interactive_items(session) == 1

    assert session.button_rows == [[link.id]]


def test_the_layout_is_listed_row_by_row() -> None:
    session = _filled()

    layout = describe_layout(session)

    assert "Row 1" in layout and "Docs" in layout and "Gamer" in layout
    assert "Later" not in layout  # defined, but not placed
    assert "nothing placed" in describe_layout(_session())


def test_template_rows_round_trip_without_stored_ids() -> None:
    session = _filled()
    data = rows_to_data(session)

    fresh = _session()
    assert restore_rows(fresh, data) == 0

    assert [[fresh.library.get(i).label for i in row] for row in fresh.button_rows] == [["Docs", "Gamer"]]  # type: ignore[union-attr]
    gamer = fresh.library.get(fresh.button_rows[0][1])
    assert gamer is not None and gamer.db_id is None
    assert gamer.config.actions == [Action(ActionType.ROLE_TOGGLE, roles=(10, 11))]


def test_restoring_rows_drops_what_does_not_fit_or_does_not_work_with_a_webhook() -> None:
    data = [
        [{"kind": "link", "label": "ok", "url": "https://example.com"}, "garbage", {"kind": "button", "label": "act"}],
        [{"kind": "button"}],
    ]
    session = _session()
    session.webhook.username = "Clank"

    dropped = restore_rows(session, data)  # type: ignore[arg-type]

    assert dropped == 3  # the garbage entry, the interactive button (webhook) and the one without label/emoji
    assert [[session.library.get(i).label for i in row] for row in session.button_rows] == [["ok"]]  # type: ignore[union-attr]


async def test_the_real_view_carries_stored_ids_in_the_right_rows() -> None:
    session = _filled()
    gamer = session.library.get(session.button_rows[0][1])
    assert gamer is not None
    gamer.db_id = 4711

    view = build_view(session)

    assert view is not None
    assert [child.row for child in view.children] == [0, 0]
    rendered = str(view.to_components())
    assert "ibtn:4711" in rendered and "https://example.com/docs" in rendered


async def test_there_is_no_view_without_buttons() -> None:
    assert build_view(_session()) is None


async def test_an_unstored_interactive_button_cannot_be_sent() -> None:
    session = _filled()

    with pytest.raises(AssertionError):
        build_view(session)

    assert [draft.label for draft in placed_drafts(session)] == ["Docs", "Gamer"]


def _selected_item(session: BuilderSession) -> ItemDraft:
    item = session.library.get(session.active_item_id or 0)
    assert item is not None
    return item


def _assert_valid(view: discord.ui.View) -> None:
    assert len(view.children) <= 25
    assert view.to_components()
    for child in view.children:
        row = child.row
        assert row is not None and 0 <= row <= 4


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_screen_of_the_embed_button_editor_builds(language: SupportedLanguage) -> None:
    session = _filled(language)
    gamer = _selected_item(session)

    views = [
        InteractiveHubView(session),
        InteractiveHubView(session, error="oops"),
        PlacementView(session, gamer.id),
        ItemActionsView(session, gamer.id),
        ItemConditionsView(session, gamer.id),
        EmbedBuilderGUI(session),
        SendConfirmView(session),
    ]
    for view in views:
        _assert_valid(view)
        assert all(len(embed) <= 6000 for embed in view.embeds)


async def test_the_embed_screens_build_empty_and_full() -> None:
    _assert_valid(InteractiveHubView(_session()))

    session = _filled()
    gamer = _selected_item(session)
    gamer.config.actions[:] = [Action(ActionType.ROLE_ADD, roles=(10,))] * 5
    gamer.config.conditions[:] = [Condition(condition_type, amount=5) for condition_type in ConditionType]
    _assert_valid(ItemActionsView(session, gamer.id, active_index=4))
    _assert_valid(ItemConditionsView(session, gamer.id, active_index=6))


async def test_the_webhook_warning_builds() -> None:
    session = _filled()

    view = WebhookConfirmView(session, WebhookSender(username="Clank"))

    _assert_valid(view)
    assert "2" in (view.embeds[0].description or "")
    assert view.embeds[0].description == screen(session.language, "webhook_confirm.description", count=2)  # shared text


async def test_buttons_of_a_loaded_message_are_taken_over() -> None:
    from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord

    session = _session()
    stored = InteractiveItemRecord(
        id=77,
        guild_id=1,
        creator_id=2,
        channel_id=3,
        message_id=1,
        kind="button",
        config_data={"version": 1, "actions": [{"type": "role_add", "roles": [10]}], "conditions": []},
    )
    payload = {
        "id": "1",
        "channel_id": "2",
        "author": {"id": "3", "username": "bot", "discriminator": "0", "avatar": None},
        "content": "hi",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "edited_timestamp": None,
        "tts": False,
        "mention_everyone": False,
        "mentions": [],
        "mention_roles": [],
        "attachments": [],
        "embeds": [],
        "pinned": False,
        "type": 0,
        "flags": 0,
        "components": [
            {
                "type": 1,
                "components": [
                    {"type": 2, "style": 5, "label": "Docs", "url": "https://example.com"},
                    {"type": 2, "style": 3, "label": "Gamer", "custom_id": "ibtn:77"},
                    {"type": 2, "style": 2, "label": "Foreign", "custom_id": "other-bot"},
                ],
            }
        ],
    }
    state = MagicMock(_get_guild=MagicMock(return_value=None))
    message = discord.Message(state=state, channel=MagicMock(), data=payload)  # type: ignore[arg-type]

    import_rows(session, message, {77: stored})

    assert len(session.button_rows) == 1 and len(session.button_rows[0]) == 2
    docs, gamer = (session.library.get(item_id) for item_id in session.button_rows[0])
    assert docs is not None and docs.is_link
    assert gamer is not None and gamer.db_id == 77 and gamer.style is discord.ButtonStyle.success
    assert session.library.loaded_db_ids == {77}

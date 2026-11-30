from types import SimpleNamespace
from unittest.mock import MagicMock

from discord import Member
from discord.ui import LayoutView

from features.misc.builder.interactive.draft import DraftKind, ItemDraft
from features.misc.builder.interactive.models import MessagePayload, PayloadKind
from features.misc.builder.interactive.outgoing.payload import build_outgoing
from features.misc.builder.interactive.outgoing.variables import render_variables


def _context() -> tuple[MagicMock, SimpleNamespace, SimpleNamespace]:
    member = MagicMock(spec=Member)
    member.mention = "<@5>"
    member.display_name = "Yannic"
    member.id = 5
    guild = SimpleNamespace(name="Clank HQ")
    channel = SimpleNamespace(mention="<#7>")
    return member, guild, channel


def test_only_the_known_placeholders_are_filled_in() -> None:
    member, guild, channel = _context()
    text = "{user} / {user.name} / {user.id} / {server} / {channel} / {unknown} / {} / {{user}}"

    rendered = render_variables(text, member=member, guild=guild, channel=channel)  # type: ignore[arg-type]

    assert rendered == "<@5> / Yannic / 5 / Clank HQ / <#7> / {unknown} / {} / {<@5>}"


def test_a_missing_channel_leaves_the_placeholder_empty() -> None:
    member, guild, _ = _context()

    assert render_variables("in {channel}!", member=member, guild=guild, channel=None) == "in !"  # type: ignore[arg-type]


def _entry(**fields: object) -> dict[str, object]:
    """One stored component or embed of a template."""
    return dict(fields)


def _build(payload: MessagePayload):  # type: ignore[no-untyped-def]
    member, guild, channel = _context()
    return build_outgoing(payload, member=member, guild=guild, channel=channel)  # type: ignore[arg-type]


def test_a_text_payload_becomes_the_content() -> None:
    message = _build(MessagePayload("Hi {user.name}"))

    assert message is not None and message.content == "Hi Yannic" and not message.embeds and message.view is None
    assert _build(MessagePayload("   ")) is None


def test_an_embed_snapshot_becomes_embeds_with_optional_text() -> None:
    data = [_entry(title="Welcome", description="to {server}"), _entry(title="Rules")]

    message = _build(MessagePayload("see below", PayloadKind.EMBED, "Welcome", data))

    assert message is not None and message.content == "see below"
    assert [embed.title for embed in message.embeds] == ["Welcome", "Rules"]
    assert _build(MessagePayload("", PayloadKind.EMBED, "x", [])) is None


def test_embeds_beyond_the_limit_or_broken_ones_are_left_out() -> None:
    data = [_entry(title=str(number)) for number in range(12)]

    message = _build(MessagePayload("", PayloadKind.EMBED, "Many", data))

    assert message is not None and len(message.embeds) == 10


async def test_a_container_snapshot_becomes_a_components_v2_message() -> None:
    data = [
        _entry(kind="text_display", content="Rules of the house"),
        _entry(
            kind="container",
            accent_colour=0x5865F2,
            spoiler=False,
            children=[_entry(kind="text_display", content="Be nice")],
        ),
    ]

    message = _build(MessagePayload("", PayloadKind.CONTAINER, "Rules", data))

    assert message is not None and isinstance(message.view, LayoutView)
    assert message.content is None and not message.embeds
    rendered = str(message.view.to_components())
    assert "Rules of the house" in rendered and "Be nice" in rendered


async def test_a_container_snapshot_leaves_out_buttons_that_run_actions() -> None:
    link = ItemDraft(id=1, kind=DraftKind.LINK, label="Docs", url="https://example.com/docs")
    action = ItemDraft(id=2, kind=DraftKind.BUTTON, label="Run")
    data = [
        _entry(kind="text_display", content="hello"),
        _entry(kind="action_row", items=[link.to_data(), action.to_data()]),
    ]

    message = _build(MessagePayload("", PayloadKind.CONTAINER, "Mixed", data))

    assert message is not None and message.view is not None
    rendered = str(message.view.to_components())
    assert "https://example.com/docs" in rendered and "Run" not in rendered and "ibtn" not in rendered


async def test_a_container_snapshot_without_usable_content_sends_nothing() -> None:
    assert _build(MessagePayload("", PayloadKind.CONTAINER, "Broken", [{"kind": "no_such_kind"}])) is None

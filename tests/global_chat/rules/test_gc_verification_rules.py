import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from discord import ButtonStyle, Colour, Forbidden, HTTPException, NotFound, SeparatorSpacing
from discord.ui import Button, Container, LayoutView, MediaGallery, TextDisplay

from core.db.repositories.global_chat.rules_repository import RulesRecord
from core.db.repositories.global_chat.user_repository import UserRecord
from core.enums.global_chat import RulesKind
from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat import config as config_module
from features.global_chat.config import RULES_VERSION, VERIFICATION_ACCENT_COLOUR
from features.global_chat.entrypoints.commands.member.member_menu import MenuPage, show_menu
from features.global_chat.rules import verification as verification_module
from features.global_chat.rules.rules import RULE_KEYS, RulesBook, rules_text
from features.global_chat.rules.verification import VerificationService, VerificationView
from features.global_chat.safety.guards import Verdict
from tests.global_chat.command_support import patch_commands
from tests.global_chat.message_support import make_message
from tests.global_chat.queue_support import last_await, pinged, settle
from tests.global_chat.runtime_support import NOW, connect, make_runtime

GERMAN, ENGLISH = SupportedLanguage.GERMAN, SupportedLanguage.ENGLISH


def _all_text(view: LayoutView) -> str:
    return "\n".join(child.content for child in view.walk_children() if isinstance(child, TextDisplay))


#
#                                       RULES
#


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_the_rules_are_numbered_and_every_one_has_a_text(language: SupportedLanguage) -> None:
    blocks = rules_text(language).split("\n\n")

    assert blocks[0] == translate(language, "global_chat.rules.intro")  # who watches over them, then the rules
    rules = blocks[1:]
    assert len(rules) == len(RULE_KEYS)
    assert rules[0].startswith("1. ")
    assert rules[-1].startswith(f"{len(RULE_KEYS)}. ")
    assert all("global_chat." not in block for block in blocks)  # a missing translation would show its key


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
def test_the_built_in_rules_look_like_the_container_of_the_team(language: SupportedLanguage) -> None:
    (container,) = RulesBook().items(language)

    assert isinstance(container, Container)
    assert container.accent_colour == Colour(15618643)  # the red bar
    kinds = [type(child).__name__ for child in container.children]
    assert kinds == ["TextDisplay", "Separator", "TextDisplay", "Separator", "MediaGallery"]
    title, line, body, second_line, gallery = container.children
    (picture,) = gallery.items  # type: ignore[attr-defined]
    assert picture.media.url == "https://i.imgur.com/zInbhua.png"  # at the very bottom
    assert second_line.spacing == SeparatorSpacing.large  # type: ignore[attr-defined]
    assert title.content == translate(language, "global_chat.rules.title")  # type: ignore[attr-defined]
    assert body.content == rules_text(language)  # type: ignore[attr-defined]
    assert (line.visible, line.spacing) == (True, SeparatorSpacing.large)  # type: ignore[attr-defined]


def test_the_built_in_rules_are_made_anew_every_time() -> None:
    book = RulesBook()

    assert book.items(GERMAN)[0] is not book.items(GERMAN)[0]


async def test_the_rules_command_shows_them_only_to_the_user(monkeypatch: pytest.MonkeyPatch) -> None:
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    patch_commands(monkeypatch, "get_language", AsyncMock(return_value=GERMAN))
    patch_commands(monkeypatch, "get_runtime", lambda: make_runtime())

    await show_menu(interaction, MenuPage.RULES)

    kwargs = last_await(interaction.response.send_message).kwargs
    assert kwargs["ephemeral"] is True
    assert translate(GERMAN, "global_chat.rules.title") in _all_text(kwargs["view"])


#
#                                       VERIFICATION
#


class Harness:
    # noinspection PyUnresolvedReferences
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime = make_runtime()
        self.config = connect(self.runtime, 1, 10, language=GERMAN)
        connect(self.runtime, 2, 20)
        self.processed: list[Any] = []

        async def process(message: Any) -> None:
            self.processed.append(message)

        self.service = VerificationService(process, self.runtime.rules)
        self.verify_user = AsyncMock()
        monkeypatch.setattr(verification_module, "verify_user", self.verify_user)
        monkeypatch.setattr(
            verification_module, "list_verified_users", AsyncMock(return_value=[UserRecord(7, NOW, RULES_VERSION)])
        )

    @staticmethod
    def message(**fields: Any) -> Any:
        message = make_message(**fields)
        prompt = SimpleNamespace(id=900, delete=AsyncMock())
        message.channel.send = AsyncMock(return_value=prompt)
        message.prompt = prompt
        return message


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(monkeypatch)


def _interaction(user_id: int) -> MagicMock:
    interaction = MagicMock()
    interaction.user = SimpleNamespace(id=user_id)
    interaction.response.send_message = AsyncMock()
    return interaction


async def test_a_user_the_database_knows_is_verified_but_one_who_accepted_older_rules_is_not(harness: Harness) -> None:
    await harness.service.load()
    harness.service.verified[8] = RULES_VERSION - 1

    assert harness.service.is_verified(7) is True
    assert harness.service.is_verified(8) is False
    assert harness.service.is_verified(9) is False


async def test_a_verified_user_passes_without_a_prompt(harness: Harness) -> None:
    await harness.service.load()
    message = harness.message(author_id=7)

    assert await harness.service.guard(message, harness.config) is None

    message.channel.send.assert_not_awaited()


async def test_the_first_message_of_a_new_user_is_held_and_they_get_one_prompt_in_the_language_of_the_server(
    harness: Harness,
) -> None:
    message = harness.message()

    verdict = await harness.service.guard(message, harness.config)

    assert verdict == Verdict(keep_message=True)
    kwargs = last_await(message.channel.send).kwargs
    assert kwargs["reference"] is message
    assert kwargs["mention_author"] is False
    assert pinged(message.channel.send) == {"parse": [], "users": [5]}  # the user is asked, nobody else is pinged
    view = kwargs["view"]
    assert "embeds" not in kwargs
    assert _all_text(view).startswith(translate(GERMAN, "global_chat.verification.title", mention="<@5>"))
    (button,) = (child for child in view.walk_children() if isinstance(child, Button))
    assert button.label == translate(GERMAN, "global_chat.verification.accept")


async def test_a_second_message_while_the_prompt_is_open_is_turned_down_without_a_new_prompt(harness: Harness) -> None:
    first, second = harness.message(), harness.message(message_id=2)
    await harness.service.guard(first, harness.config)

    verdict = await harness.service.guard(second, harness.config)

    assert verdict == Verdict("verification_pending")
    second.channel.send.assert_not_awaited()


@pytest.mark.parametrize("error", [Forbidden, HTTPException])
async def test_a_prompt_that_cannot_be_sent_turns_the_message_down_and_allows_a_new_try(
    harness: Harness, error: type[HTTPException], caplog: pytest.LogCaptureFixture
) -> None:
    message = harness.message()
    message.channel.send.side_effect = error(SimpleNamespace(status=403, reason="x"), "no")

    with caplog.at_level(logging.INFO, logger="discord"):
        assert await harness.service.guard(message, harness.config) == Verdict("error")

    assert harness.service._prompts == {}
    assert "Could not send the verification prompt" in caplog.text


async def test_accepting_stores_the_user_removes_the_prompt_and_sends_the_held_message_on(harness: Harness) -> None:
    message = harness.message()
    await harness.service.guard(message, harness.config)
    view = last_await(message.channel.send).kwargs["view"]
    interaction = _interaction(5)

    assert await view.interaction_check(interaction) is True
    await view._on_accept(interaction)
    await settle()

    assert last_await(harness.verify_user).args[:2] == (5, RULES_VERSION)
    assert harness.service.is_verified(5)
    message.prompt.delete.assert_awaited_once()
    message.delete.assert_not_awaited()  # the held message goes its way - the pipeline deletes it when it is done
    assert harness.processed == [message]
    assert last_await(interaction.response.send_message).args[0] == translate(GERMAN, "global_chat.verification.accepted")
    assert view.is_finished()
    assert harness.service._prompts == {}


async def test_only_the_user_of_the_prompt_can_press_its_button(harness: Harness) -> None:
    message = harness.message()
    await harness.service.guard(message, harness.config)
    view = last_await(message.channel.send).kwargs["view"]
    stranger = _interaction(99)

    assert await view.interaction_check(stranger) is False

    assert last_await(stranger.response.send_message).args[0] == translate(GERMAN, "global_chat.verification.not_for_you")
    assert stranger.response.send_message.await_args.kwargs["ephemeral"] is True
    harness.verify_user.assert_not_awaited()


async def test_a_confirmation_that_cannot_be_saved_leaves_the_user_unverified(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    harness.verify_user.side_effect = ConnectionError("down")
    message = harness.message()
    await harness.service.guard(message, harness.config)
    view = last_await(message.channel.send).kwargs["view"]
    interaction = _interaction(5)

    with caplog.at_level(logging.ERROR, logger="discord"):
        await view._on_accept(interaction)

    assert not harness.service.is_verified(5)
    assert last_await(interaction.response.send_message).args[0] == translate(GERMAN, "global_chat.verification.failed")
    assert 5 in harness.service._prompts  # the prompt stays: they can press again
    assert harness.processed == []


async def test_a_prompt_that_nobody_answers_is_discarded_with_the_message(harness: Harness) -> None:
    message = harness.message()
    await harness.service.guard(message, harness.config)
    view = last_await(message.channel.send).kwargs["view"]

    await view.on_timeout()
    await harness.service.expire(5)  # a second expiry (the user is gone from the list) does nothing

    message.prompt.delete.assert_awaited_once()
    message.delete.assert_awaited_once()
    assert harness.service._prompts == {}
    assert harness.processed == []


async def test_a_message_that_is_gone_already_does_not_matter_when_a_prompt_ends(harness: Harness) -> None:
    message = harness.message()
    message.delete.side_effect = NotFound(SimpleNamespace(status=404, reason="x"), "gone")
    await harness.service.guard(message, harness.config)

    await harness.service.expire(5)

    message.delete.assert_awaited_once()


async def test_closing_removes_the_prompts_and_stops_their_views(harness: Harness) -> None:
    message = harness.message()
    await harness.service.guard(message, harness.config)
    view = last_await(message.channel.send).kwargs["view"]

    await harness.service.close()

    message.prompt.delete.assert_awaited_once()
    message.delete.assert_not_awaited()  # the message of the user stays
    assert view.is_finished()
    assert harness.service._prompts == {}


async def test_the_view_knows_its_user_and_language(harness: Harness) -> None:
    view = VerificationView(harness.service, 5, ENGLISH)

    assert (view.user_id, view.language) == (5, ENGLISH)
    assert translate(ENGLISH, "global_chat.verification.consent") in _all_text(view)


async def test_nothing_happens_when_there_is_no_message_to_delete() -> None:
    await VerificationService._discard(None)


#
#                                       THE PROMPT
#


# noinspection PyProtectedMember
def _embed_rules(harness: Harness, language: SupportedLanguage = GERMAN) -> None:
    """Let the Global-Team have made the rules of a language with the embed builder."""
    embeds: list[dict[str, object]] = [{"title": "House rules", "description": "1. Be kind", "color": 5793266}]
    harness.runtime.rules._replaced[language] = RulesRecord(language, RulesKind.EMBED, "Read this", embeds, 5, NOW)


def _container(view: LayoutView) -> Container:
    (container,) = view.children
    assert isinstance(container, Container)
    return container


async def _prompt(harness: Harness, language: SupportedLanguage = GERMAN) -> LayoutView:
    message = harness.message()
    await harness.service.guard(message, replace(harness.config, language=language))
    return last_await(message.channel.send).kwargs["view"]


async def test_the_prompt_is_one_container_built_as_the_template_says_with_the_button_at_the_bottom(
    harness: Harness,
) -> None:
    container = _container(await _prompt(harness))

    assert container.accent_colour == Colour(VERIFICATION_ACCENT_COLOUR) == Colour(8121759)
    assert [type(child).__name__ for child in container.children] == [
        "TextDisplay",
        "TextDisplay",
        "Separator",
        "TextDisplay",
        "Separator",
        "MediaGallery",
        "ActionRow",  # the button is appended at the very bottom
    ]
    title, consent, first, how, second, banner, row = container.children
    assert title.content == "## <a:Info:810178313733013504> - Einen Moment noch, <@5>.."  # type: ignore[attr-defined]
    assert consent.content == (  # type: ignore[attr-defined]
        "<:arrow2:893217987396513853> Beim chatten innerhalb dieses Global-Chats erklärst du dich mit unserem "
        "**Global-Chat Regelwerk** (einsehbar via `/global-chat` → **Regeln**) **einverstanden**."
    )
    assert how.content == (  # type: ignore[attr-defined]
        "### `💡` - SO FUNKTIONIERT DER CHAT..\n"
        "<:arrow1:893218080090640455>Alle Nachrichten, die du hier sendest, werden auf andere Discord-Server geteilt, die "
        "auch den Global-Chat aktiviert haben. Andere Server können dein Profilbild, deinen Account und deine Nachricht "
        "sehen.\n\n"
        "Mithilfe von dem Slashbefehl `/global-chat` kannst du deine eigenen Nachrichten in diesem Chat bearbeiten oder "
        "löschen, einen Nickname wählen und bestimmen, was andere von dir sehen."
    )
    assert [(sep.visible, sep.spacing) for sep in (first, second)] == [(True, SeparatorSpacing.large)] * 2  # type: ignore[attr-defined]
    assert [(item.media.url, item.description) for item in banner.items] == [  # type: ignore[attr-defined]
        ("https://i.imgur.com/JkT98BM.png", "Global-Chat Banner")
    ]
    (button,) = row.children  # type: ignore[attr-defined]
    assert (button.label, button.style) == (translate(GERMAN, "global_chat.verification.accept"), ButtonStyle.success)


async def test_the_english_prompt_has_every_text(harness: Harness) -> None:
    text = _all_text(await _prompt(harness, ENGLISH))

    assert "Just a moment, <@5>.." in text
    assert "`/global-chat` → **Rules**" in text
    assert "`/global-chat` you can edit or delete" in text
    assert "global_chat." not in text and "{" not in text


async def test_without_a_banner_the_button_is_still_the_last_part(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_module, "BANNER_URL", None)

    container = _container(await _prompt(harness))

    assert [type(child).__name__ for child in container.children][-3:] == ["TextDisplay", "Separator", "ActionRow"]
    assert not any(isinstance(child, MediaGallery) for child in container.children)


async def test_the_rules_are_not_in_the_prompt_even_when_the_team_built_them_with_embeds(harness: Harness) -> None:
    _embed_rules(harness)
    message = harness.message()

    await harness.service.guard(message, harness.config)

    kwargs = last_await(message.channel.send).kwargs
    assert "embeds" not in kwargs  # (the rules are read with the command the prompt names)
    assert not any("House rules" in text for text in _all_text(kwargs["view"]).split("\n"))
    assert isinstance(kwargs["view"], VerificationView)


@pytest.mark.parametrize("language", [ENGLISH, GERMAN])
async def test_the_prompt_fits_what_discord_allows(language: SupportedLanguage, harness: Harness) -> None:
    view = await _prompt(harness, language)

    assert sum(len(text) for text in _all_text(view).split("\n")) <= 4000
    assert sum(1 for _ in view.walk_children()) <= 40

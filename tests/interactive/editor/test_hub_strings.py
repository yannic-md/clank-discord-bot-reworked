import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.views.gui import MainView
from features.misc.builder.container.views.interactive import InteractiveHubView as ContainerHub
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.views.gui import EmbedBuilderGUI
from features.misc.builder.embed.views.interactive import InteractiveHubView as EmbedHub
from features.misc.builder.interactive.models import INTERACTIVE_EMOJI

LOCALES = Path(__file__).resolve().parents[3] / "locales"


def _channel() -> MagicMock:
    channel = MagicMock()
    channel.permissions_for.return_value.manage_webhooks = True
    return channel


@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_both_builders_show_the_same_buttons_and_dropdowns_entry(language: SupportedLanguage) -> None:
    label = translate(language, "builder.select.interactive.label")
    description = translate(language, "builder.select.interactive.description")
    container = ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=_channel(), language=language
    )
    embed = BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=_channel(), language=language
    )

    container_options = [o for item in MainView(container).walk_children() for o in getattr(item, "options", [])]
    container_entry = next(o for o in container_options if o.value == "interactive")
    embed_entry = next(o for o in EmbedBuilderGUI(embed).edit_options.options if o.value == "embed_buttons")

    assert container_entry.label == f"{label} (0)" and container_entry.description == description
    assert (embed_entry.label, embed_entry.description) == (label, description)
    assert EmbedHub(embed).info_embed.title == f"{INTERACTIVE_EMOJI} ~ {label}"
    assert any(label in getattr(item, "content", "") for item in ContainerHub(container).walk_children())


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_entry_is_translated_once_not_per_builder(language: str) -> None:
    for name, key in (("container", "interactive"), ("embed", "embed_buttons")):
        data = json.loads((LOCALES / language / "builder" / f"{name}.json").read_text(encoding="utf8"))
        assert key not in data["select"]
    shared = json.loads((LOCALES / language / "builder" / "builder.json").read_text(encoding="utf8"))
    assert set(shared["select"]["interactive"]) == {"label", "description"}

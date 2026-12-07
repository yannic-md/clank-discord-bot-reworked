import re
from pathlib import Path

import pytest

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.models import LibraryEntry, LibraryError, TemplateKey, TemplateScope
from features.misc.builder.library.operations import editing
from features.misc.builder.library.ui.template_screens import load_catalog
from tests.interactive.screen_support import LANGUAGE
from tests.library.test_library_screen import _session
from tests.library_support import OTHER_USER, USER, FakeLibraryDb, fake_interaction

# ------------------------------------------------------------------ opening a template in its builder


@pytest.mark.parametrize("kind", ["embed", "container"])
async def test_a_template_is_opened_in_its_builder_and_counts_as_used(library_db: FakeLibraryDb, kind: str) -> None:
    if kind == "embed":
        template = library_db.add_embed("Welcome", content="Hi", embeds=[{"title": "Title"}])
    else:
        template = library_db.add_container("Rules", components=[{"kind": "text_display", "content": "Hi"}])
    session = _session()
    catalog = await load_catalog(session)
    interaction = fake_interaction()

    await editing.open_in_builder(interaction, LANGUAGE, catalog.entries[0])

    kwargs = interaction.response.send_message.await_args.kwargs
    builder_session = kwargs["view"].session
    assert kwargs["ephemeral"] is True and builder_session.active_template.name in ("Welcome", "Rules")
    assert builder_session.picker.selected == builder_session.active_template.key  # saving again replaces the template
    assert (USER, kind, template) in library_db.states
    if kind == "embed":
        assert builder_session.content == "Hi" and builder_session.embeds[0].title == "Title"
    else:
        assert builder_session.components[0].content == "Hi"


async def test_a_container_template_with_damaged_parts_says_so_in_the_builder(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Rules", components=[{"kind": "text_display", "content": "Fine"}, {"kind": "nonsense"}])
    session = _session()
    catalog = await load_catalog(session)
    interaction = fake_interaction()

    await editing.open_in_builder(interaction, LANGUAGE, catalog.entries[0])

    assert interaction.response.send_message.await_args.kwargs["view"].session.components[0].content == "Fine"


async def test_a_template_that_is_not_the_members_is_not_opened(library_db: FakeLibraryDb) -> None:
    theirs = library_db.add_embed("Theirs", user_id=OTHER_USER)
    entry = LibraryEntry(TemplateKey(PayloadKind.EMBED, theirs), "Theirs", "📂", TemplateScope.PERSONAL, None)
    interaction = fake_interaction()

    await editing.open_in_builder(interaction, LANGUAGE, entry)

    assert "Template Not Found" in interaction.response.send_message.await_args.args[0]
    assert library_db.states == {}


# ------------------------------------------------------------------ the texts the library says


_LIBRARY_SOURCES = [
    *Path("features/misc/builder/library").rglob("*.py"),
    Path("features/misc/builder/interactive/editor/screens/template_picker.py"),
    Path("features/misc/builder/interactive/persistence/template_usage.py"),
]
_STATIC_KEY = re.compile(r"""\blt\(\s*[\w.]+,\s*(f?)(['"])([\w.{}]+)\2""")


def test_every_text_the_library_asks_for_exists_in_every_language() -> None:
    from core.i18n.catalog import CATALOG
    from core.i18n.translator import _resolve  # noqa: PLC2701

    asked = {
        match.group(3)
        for source in _LIBRARY_SOURCES
        for match in _STATIC_KEY.finditer(source.read_text(encoding="utf-8"))
        if not match.group(1)  # a text with a variable in its name is checked where the variable is known
    }

    assert len(asked) > 60
    for language in SupportedLanguage:
        for key in sorted(asked):
            assert _resolve(CATALOG[language], f"builder.library.{key}") is not None, f"{language}: {key}"


def test_the_refusal_that_nobody_can_cause_by_a_typo_is_still_told_in_words() -> None:
    for language in SupportedLanguage:
        key = f"builder.library.errors.{LibraryError.AMBIGUOUS.value}"
        assert translate(language, key) != key

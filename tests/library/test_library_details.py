from datetime import datetime
from typing import Any

import pytest

from features.misc.builder.formatting import format_number
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core.messages import lt
from features.misc.builder.library.core.models import LibraryEntry, TemplateCatalog, TemplateKey, TemplateScope
from features.misc.builder.library.ui import details, picker
from features.misc.builder.library.ui.details import TemplateDetails, details_sections, load_details
from features.misc.builder.library.ui.session import LibrarySession
from features.misc.builder.library.ui.template_screens import load_catalog, requester_of
from tests.interactive.screen_support import LANGUAGE
from tests.library_support import GUILD, OTHER_USER, USER, FakeLibraryDb, fake_interaction
from tests.shared_support import dicts

BUTTON = {"kind": "button", "label": "Click", "style": "primary", "config": {"actions": [{"type": "delete_message"}]}}
SELECT = {"kind": "select", "options": [{"description": "not a text of the message"}]}
THE_FIRST_OF_JANUARY = "<t:1767225600:d>"


def _session() -> LibrarySession:
    interaction = fake_interaction()
    return LibrarySession(
        language=LANGUAGE,
        guild_id=GUILD,
        slashcmd_author_id=USER,
        slashcmd_author=interaction.user,
        slashcmd_channel=interaction.channel,
    )


async def _details_of_the_only_template() -> tuple[TemplateDetails, TemplateCatalog]:
    """What is known about the one template there is, and the catalog it was found in."""
    session = _session()
    catalog = await load_catalog(session)
    loaded = await load_details(requester_of(session), catalog.entries[0])
    assert loaded is not None
    return loaded, catalog


# ------------------------------------------------------------------ what a template is made of


async def test_an_embed_template_counts_its_embeds_its_texts_and_its_variables(library_db: FakeLibraryDb) -> None:
    library_db.add_embed(
        "Welcome",
        content="Hi {user}",
        embeds=[
            {"title": "Hello {server}", "description": "Typo {usr}", "fields": [{"name": "n", "value": "v"}]},
            {"title": "Two"},
        ],
    )

    loaded, _ = await _details_of_the_only_template()

    texts = ["Hi {user}", "Hello {server}", "Typo {usr}", "n", "v", "Two"]
    assert loaded.parts == 2 and loaded.length == sum(len(text) for text in texts)
    assert loaded.known == ("user", "server") and loaded.unknown == ("usr",)
    assert loaded.has_actions is False and loaded.places == 0


async def test_a_container_template_counts_its_components_and_the_texts_of_texts_thumbnails_and_galleries(
    library_db: FakeLibraryDb,
) -> None:
    components: list[Any] = [  # (`Any`: what is no component is in the list on purpose)
        {"kind": "text_display", "content": "Hi {user.name}", "thumbnail_description": "A thumbnail"},
        {
            "kind": "container",
            "children": [
                {"kind": "text_display", "content": "Inside"},
                {"kind": "media_gallery", "items": [{"description": "First"}, {"description": ""}, "junk", {"x": 1}]},
                "junk",
            ],
        },
        {"kind": "action_row", "items": [SELECT]},
        "junk",
    ]
    library_db.add_container("Rules", components=components)

    loaded, _ = await _details_of_the_only_template()

    assert loaded.parts == 5  # a text, a container with a text and a gallery in it, and a row - what is no component is none
    assert loaded.length == len("Hi {user.name}") + len("A thumbnail") + len("Inside") + len("First")
    assert loaded.known == ("user.name",) and loaded.unknown == ()
    assert loaded.has_actions is True  # the dropdown in the row


@pytest.mark.usefixtures("library_db")
async def test_a_template_whose_components_are_no_list_has_no_parts_and_no_texts() -> None:
    assert details._container_texts("junk") == [] and details._count_components(None) == 0  # noqa: SLF001
    assert details._container_texts(dicts({"kind": "media_gallery", "items": "junk"})) == []  # noqa: SLF001
    assert details._container_texts(dicts({"kind": "text_display", "content": ""})) == []  # noqa: SLF001


async def test_the_places_that_use_a_template_are_counted(library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("Welcome")
    await library_db.record_usage("embed", template, GUILD, "interactive", "a")
    await library_db.record_usage("embed", template, GUILD, "interactive", "b")

    loaded, catalog = await _details_of_the_only_template()

    _, content = details_sections(LANGUAGE, catalog, loaded)
    assert loaded.places == 2 and lt(LANGUAGE, "details.used", count=2) in content


async def test_a_template_that_is_gone_or_not_theirs_has_no_details(library_db: FakeLibraryDb) -> None:
    theirs = library_db.add_embed("Theirs", user_id=OTHER_USER)
    requester = requester_of(_session())

    for key in (TemplateKey(PayloadKind.EMBED, theirs), TemplateKey(PayloadKind.EMBED, 999)):
        entry = LibraryEntry(key, "Theirs", "👋", TemplateScope.PERSONAL, None)
        assert await load_details(requester, entry) is None


# ------------------------------------------------------------------ what the screen says


async def test_the_first_block_says_what_the_template_is(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Welcome", emoji="🎉")
    library_db.add_embed("Welcome", folder_id=folder, content="Hi")
    loaded, catalog = await _details_of_the_only_template()

    general, _ = details_sections(LANGUAGE, catalog, loaded)

    assert general == "\n".join(
        [
            lt(
                LANGUAGE, "details.type", kind=lt(LANGUAGE, "kind.embed"), parts=lt(LANGUAGE, "details.parts.embed", count=1)
            ),
            lt(
                LANGUAGE,
                "details.owner",
                emoji=picker.SCOPE_EMOJIS[TemplateScope.PERSONAL],
                owner=lt(LANGUAGE, "scope.personal"),
            ),
            lt(LANGUAGE, "details.folder", folder="🎉 Welcome"),
            lt(LANGUAGE, "details.created", date=THE_FIRST_OF_JANUARY),
            lt(LANGUAGE, "details.changed", date=THE_FIRST_OF_JANUARY),
        ]
    )  # the dates are shown the way Discord shows a date to its reader


async def test_the_second_block_says_what_is_in_the_template(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome", content="Hi")
    loaded, catalog = await _details_of_the_only_template()

    _, content = details_sections(LANGUAGE, catalog, loaded)

    assert content == "\n".join(
        [
            lt(LANGUAGE, "details.length", count=3, length=format_number(LANGUAGE, 3)),  # "Hi" and the title "x"
            lt(LANGUAGE, "details.variables", variables=lt(LANGUAGE, "details.no_variables")),
            lt(LANGUAGE, "details.used_in", used=lt(LANGUAGE, "details.not_used")),
        ]
    )


async def test_a_template_of_the_server_that_has_actions_says_so(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Rules", rows=[[BUTTON]])
    loaded, catalog = await _details_of_the_only_template()

    general, content = details_sections(LANGUAGE, catalog, loaded)

    assert (
        lt(LANGUAGE, "details.owner", emoji=picker.SCOPE_EMOJIS[TemplateScope.SERVER], owner=lt(LANGUAGE, "scope.server"))
        in general
    )
    assert lt(LANGUAGE, "details.actions") in content


async def test_a_container_template_in_no_folder_has_no_line_about_the_folder(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Rules", folder_id=999)  # the folder is gone
    loaded, catalog = await _details_of_the_only_template()

    general, _ = details_sections(LANGUAGE, catalog, loaded)

    assert lt(LANGUAGE, "details.parts.container", count=1) in general
    assert "📁" not in general and len(general.split("\n")) == 4  # the type, the owner and the two dates


async def test_unknown_variables_are_marked_and_a_long_list_is_cut_short(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Many", content=" ".join(f"{{{name}}}" for name in details_variables()) + " {typo}")
    loaded, catalog = await _details_of_the_only_template()

    _, content = details_sections(LANGUAGE, catalog, loaded)

    assert "`{server.members}` …" in content  # the eighth is the last that is named
    assert "`{channel}`" not in content
    assert "⚠️ `{typo}`" in content


def details_variables() -> tuple[str, ...]:
    """Every variable the message actions know - eleven, more than the screen names."""
    from features.misc.builder.interactive.outgoing.variables import VARIABLES

    return VARIABLES


async def test_a_template_without_a_date_has_a_dash(library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("Welcome")
    library_db.rows[("embed", template)]["created_at"] = None
    loaded, catalog = await _details_of_the_only_template()

    general, _ = details_sections(LANGUAGE, catalog, loaded)

    assert lt(LANGUAGE, "details.created", date="—") in general
    assert lt(LANGUAGE, "details.changed", date=THE_FIRST_OF_JANUARY) in general
    assert details._date(datetime(2026, 1, 1)) == THE_FIRST_OF_JANUARY  # noqa: SLF001

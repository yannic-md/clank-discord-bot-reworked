import pytest

from core.discord_api.limits import MAX_TEMPLATES_PERSONAL
from features.misc.builder.interactive.models import PayloadKind
from features.misc.builder.library.core import service
from features.misc.builder.library.core.models import LibraryError, TemplateKey, TemplateScope
from features.misc.builder.library.core.service import ContainerPayload, EmbedPayload
from tests.library_support import GUILD, OTHER_GUILD, OTHER_USER, USER, FakeLibraryDb, requester

EMBED, CONTAINER = PayloadKind.EMBED, PayloadKind.CONTAINER
PERSONAL, SERVER = TemplateScope.PERSONAL, TemplateScope.SERVER


TITLE: list[dict[str, object]] = [{"title": "x"}]
SEPARATOR: list[dict[str, object]] = [{"kind": "separator"}]


def _embed_payload(content: str = "Hello") -> EmbedPayload:
    return EmbedPayload(content, list(TITLE), [])


def _key(kind: PayloadKind, template_id: int) -> TemplateKey:
    return TemplateKey(kind, template_id)


# ------------------------------------------------------------------ what somebody can use


async def test_a_user_sees_their_own_templates_and_those_of_their_server_and_nobody_elses(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Mine")
    library_db.add_server_embed("Ours")
    library_db.add_embed("Theirs", user_id=OTHER_USER)
    library_db.add_embed("Elsewhere", user_id=0, guild_id=OTHER_GUILD)

    catalog = await service.load_catalog(requester())

    assert [(entry.name, entry.scope) for entry in catalog.entries] == [("Mine", PERSONAL), ("Ours", SERVER)]
    assert catalog.has_server_templates


async def test_the_catalog_has_the_folders_of_both_owners_and_what_the_user_keeps(library_db: FakeLibraryDb) -> None:
    mine = library_db.add_folder("Mine")
    ours = library_db.add_folder("Ours", user_id=0, guild_id=GUILD)
    library_db.add_folder("Theirs", user_id=OTHER_USER)
    template_id = library_db.add_embed("Welcome", folder_id=mine)
    await library_db.set_favourite(USER, "embed", template_id, True)
    await library_db.touch_used(USER, "embed", template_id)

    catalog = await service.load_catalog(requester())

    assert [(folder.name, folder.scope) for folder in catalog.folders] == [("Mine", PERSONAL), ("Ours", SERVER)]
    assert ours in [folder.id for folder in catalog.folders]
    (entry,) = catalog.entries
    assert entry.favourite
    assert entry.last_used_at is not None
    assert entry.folder_id == mine


async def test_a_template_is_found_by_its_key_only_for_those_who_may_use_it(library_db: FakeLibraryDb) -> None:
    mine = library_db.add_embed("Mine")
    theirs = library_db.add_embed("Theirs", user_id=OTHER_USER)
    elsewhere = library_db.add_server_embed("Elsewhere")
    library_db.rows[("embed", elsewhere)]["guild_id"] = OTHER_GUILD

    found = await service.get_entry(requester(), _key(EMBED, mine))
    assert not isinstance(found, LibraryError)
    assert found.name == "Mine"
    for hidden in (theirs, elsewhere, 99999):
        assert await service.get_entry(requester(), _key(EMBED, hidden)) is LibraryError.NOT_FOUND
        assert await service.load_record(requester(), _key(EMBED, hidden)) is LibraryError.NOT_FOUND


async def test_the_payload_of_a_template_is_loaded_with_its_kind(library_db: FakeLibraryDb) -> None:
    embed_id = library_db.add_embed("Welcome", content="Hi", embeds=[{"title": "x"}])
    container_id = library_db.add_container("Rules", components=[{"kind": "separator"}])

    embed = await service.load_record(requester(), _key(EMBED, embed_id))
    container = await service.load_record(requester(), _key(CONTAINER, container_id))

    assert not isinstance(embed, LibraryError)
    assert not isinstance(container, LibraryError)
    assert service.payload_of(embed) == EmbedPayload("Hi", list(TITLE), [])
    assert service.payload_of(container) == ContainerPayload(list(SEPARATOR))


# ------------------------------------------------------------------ saving


async def test_a_template_is_saved_for_the_user_and_found_again(library_db: FakeLibraryDb) -> None:
    saved = await service.save_template(requester(), scope=PERSONAL, name=" Welcome ", icon="👋", payload=_embed_payload())

    assert isinstance(saved, TemplateKey)
    assert saved.kind is EMBED
    row = library_db.rows[("embed", saved.id)]
    assert (row["name"], row["user_id"], row["guild_id"]) == ("Welcome", USER, 0)


async def test_saving_replaces_a_template_only_of_the_same_owner_kind_and_name(library_db: FakeLibraryDb) -> None:
    library_db.add_embed("Welcome")
    library_db.add_server_embed("Ours")
    manager = requester(manages_server=True)
    replaces = service.replaces_template

    assert await replaces(requester(), PERSONAL, _embed_payload(), "welcome")  # not told apart by case
    assert await replaces(requester(), PERSONAL, _embed_payload(), " Welcome ")  # nor by the blanks around it
    assert not await replaces(requester(), PERSONAL, _embed_payload(), "Other")
    assert not await replaces(requester(), PERSONAL, ContainerPayload([]), "Welcome")  # the other kind
    assert not await replaces(requester(), PERSONAL, _embed_payload(), "Ours")  # the server's - another owner
    assert await replaces(manager, SERVER, _embed_payload(), "Ours")
    assert not await replaces(manager, SERVER, _embed_payload(), "Welcome")
    assert not await replaces(requester(), PERSONAL, _embed_payload(), "   ")  # no name at all


async def test_saving_where_one_may_not_save_replaces_nothing_it_is_refused(library_db: FakeLibraryDb) -> None:
    library_db.add_server_embed("Ours")

    assert not await service.replaces_template(requester(), SERVER, _embed_payload(), "Ours")  # no right to save there
    assert (
        await service.save_template(requester(), scope=SERVER, name="Ours", icon="👋", payload=_embed_payload())
        is LibraryError.NO_PERMISSION
    )


def test_a_payload_tells_which_kind_of_template_it_makes() -> None:
    assert service.payload_kind(_embed_payload()) is EMBED and service.payload_kind(ContainerPayload([])) is CONTAINER


async def test_a_container_template_is_saved_too(library_db: FakeLibraryDb) -> None:
    saved = await service.save_template(
        requester(), scope=PERSONAL, name="Rules", icon="📜", payload=ContainerPayload(list(SEPARATOR))
    )

    assert isinstance(saved, TemplateKey)
    assert saved.kind is CONTAINER
    assert library_db.rows[("container", saved.id)]["components"] == [{"kind": "separator"}]


async def test_a_template_of_the_same_name_is_replaced_not_added(library_db: FakeLibraryDb) -> None:
    first = await service.save_template(
        requester(), scope=PERSONAL, name="Welcome", icon="👋", payload=_embed_payload("old")
    )
    second = await service.save_template(
        requester(), scope=PERSONAL, name="WELCOME", icon="👋", payload=_embed_payload("new")
    )

    assert first == second
    assert len(library_db.rows) == 1
    assert isinstance(first, TemplateKey)
    assert library_db.rows[("embed", first.id)]["content"] == "new"


async def test_the_same_name_is_fine_for_the_other_kind_and_the_other_owner(library_db: FakeLibraryDb) -> None:
    library_db.add_container("Welcome")
    library_db.add_embed("Welcome", user_id=OTHER_USER)

    saved = await service.save_template(requester(), scope=PERSONAL, name="Welcome", icon="👋", payload=_embed_payload())

    assert isinstance(saved, TemplateKey)
    assert len(library_db.rows) == 3


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_a_name_that_is_empty_or_too_long_is_refused(library_db: FakeLibraryDb, name: str) -> None:
    saved = await service.save_template(requester(), scope=PERSONAL, name=name, icon="👋", payload=_embed_payload())

    assert saved is LibraryError.NAME_INVALID and library_db.rows == {}


async def test_a_new_template_beyond_the_limit_is_refused_but_a_replacement_is_not(
    library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "MAX_TEMPLATES_PERSONAL", 2)
    library_db.add_embed("One")
    library_db.add_container("Two")  # the limit counts both kinds together

    refused = await service.save_template(requester(), scope=PERSONAL, name="Three", icon="👋", payload=_embed_payload())
    replaced = await service.save_template(requester(), scope=PERSONAL, name="one", icon="👋", payload=_embed_payload())

    assert refused is LibraryError.LIMIT_REACHED
    assert isinstance(replaced, TemplateKey)


async def test_the_limit_of_the_server_is_its_own(library_db: FakeLibraryDb, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "MAX_TEMPLATES_SERVER", 1)
    library_db.add_server_embed("One")
    for number in range(5):
        library_db.add_embed(f"Mine {number}")  # their own do not count against the server

    refused = await service.save_template(
        requester(manages_server=True), scope=SERVER, name="Two", icon="👋", payload=_embed_payload()
    )

    assert refused is LibraryError.LIMIT_REACHED
    assert service.limit_for(PERSONAL) == MAX_TEMPLATES_PERSONAL and service.limit_for(SERVER) == 1


async def test_only_those_who_manage_the_server_save_templates_for_it(library_db: FakeLibraryDb) -> None:
    refused = await service.save_template(requester(), scope=SERVER, name="Ours", icon="👋", payload=_embed_payload())
    saved = await service.save_template(
        requester(manages_server=True), scope=SERVER, name="Ours", icon="👋", payload=_embed_payload()
    )

    assert refused is LibraryError.NO_PERMISSION
    assert isinstance(saved, TemplateKey)
    row = library_db.rows[("embed", saved.id)]
    assert (row["user_id"], row["guild_id"]) == (0, GUILD)


async def test_a_template_can_only_go_into_a_folder_of_its_owner(library_db: FakeLibraryDb) -> None:
    mine = library_db.add_folder("Mine")
    ours = library_db.add_folder("Ours", user_id=0, guild_id=GUILD)
    theirs = library_db.add_folder("Theirs", user_id=OTHER_USER)

    fine = await service.save_template(
        requester(), scope=PERSONAL, name="A", icon="👋", payload=_embed_payload(), folder_id=mine
    )
    for wrong in (ours, theirs, 999):
        refused = await service.save_template(
            requester(), scope=PERSONAL, name="B", icon="👋", payload=_embed_payload(), folder_id=wrong
        )
        assert refused is LibraryError.FOLDER_NOT_FOUND
    on_server = await service.save_template(
        requester(manages_server=True), scope=SERVER, name="C", icon="👋", payload=_embed_payload(), folder_id=ours
    )

    assert isinstance(fine, TemplateKey)
    assert isinstance(on_server, TemplateKey)


# ------------------------------------------------------------------ changing


async def test_a_template_is_renamed_unless_the_name_is_taken(library_db: FakeLibraryDb) -> None:
    first = library_db.add_embed("One")
    library_db.add_embed("Two")
    library_db.add_container("Free")  # the other kind may have the name

    assert await service.rename_template(requester(), _key(EMBED, first), "Two") is LibraryError.NAME_TAKEN
    assert await service.rename_template(requester(), _key(EMBED, first), "  ") is LibraryError.NAME_INVALID
    assert await service.rename_template(requester(), _key(EMBED, first), "Free") is None
    assert await service.rename_template(requester(), _key(EMBED, first), "FREE") is None  # its own name, in other letters
    assert library_db.rows[("embed", first)]["name"] == "FREE"


async def test_nobody_changes_the_templates_of_somebody_else(library_db: FakeLibraryDb) -> None:
    theirs = library_db.add_embed("Theirs", user_id=OTHER_USER)
    key = _key(EMBED, theirs)

    assert await service.rename_template(requester(), key, "Mine") is LibraryError.NOT_FOUND
    assert await service.move_template(requester(), key, None) is LibraryError.NOT_FOUND
    assert await service.delete_template(requester(), key) is LibraryError.NOT_FOUND
    assert await service.set_favourite(requester(), key, True) is LibraryError.NOT_FOUND
    assert await service.duplicate_template(requester(), key) is LibraryError.NOT_FOUND
    assert library_db.rows[("embed", theirs)]["name"] == "Theirs" and library_db.states == {}


async def test_the_templates_of_the_server_are_only_changed_by_those_who_manage_it(library_db: FakeLibraryDb) -> None:
    ours = library_db.add_server_embed("Ours")
    key = _key(EMBED, ours)

    for change in (
        service.rename_template(requester(), key, "New"),
        service.move_template(requester(), key, None),
        service.delete_template(requester(), key),
    ):
        assert await change is LibraryError.NO_PERMISSION
    assert await service.set_favourite(requester(), key, True) is None  # a favourite is the user's own
    assert await service.rename_template(requester(manages_server=True), key, "New") is None


async def test_a_template_moves_into_a_folder_of_its_owner_and_out_again(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Mine")
    other = library_db.add_folder("Theirs", user_id=OTHER_USER)
    template = library_db.add_embed("A")
    key = _key(EMBED, template)

    assert await service.move_template(requester(), key, folder) is None
    assert library_db.rows[("embed", template)]["folder_id"] == folder
    assert await service.move_template(requester(), key, other) is LibraryError.FOLDER_NOT_FOUND
    assert await service.move_template(requester(), key, None) is None
    assert library_db.rows[("embed", template)]["folder_id"] is None


async def test_deleting_a_template_also_forgets_the_favourites_and_the_places_that_used_it(
    library_db: FakeLibraryDb,
) -> None:
    template = library_db.add_embed("A")
    await library_db.set_favourite(USER, "embed", template, True)
    await library_db.record_usage("embed", template, GUILD, "interactive", "item:1")

    assert await service.delete_template(requester(), _key(EMBED, template)) is None

    assert library_db.rows == {} and library_db.states == {} and library_db.usages == []
    assert await service.delete_template(requester(), _key(EMBED, template)) is LibraryError.NOT_FOUND


async def test_a_template_is_copied_under_a_new_name_with_its_folder(library_db: FakeLibraryDb) -> None:
    folder = library_db.add_folder("Mine")
    template = library_db.add_embed("Welcome", folder_id=folder, content="Hi")

    first = await service.duplicate_template(requester(), _key(EMBED, template))
    second = await service.duplicate_template(requester(), _key(EMBED, template), suffix="Kopie")

    assert isinstance(first, TemplateKey)
    assert isinstance(second, TemplateKey)
    assert library_db.rows[("embed", first.id)]["name"] == "Welcome (copy)"
    assert library_db.rows[("embed", second.id)]["name"] == "Welcome (Kopie)"
    copy = library_db.rows[("embed", first.id)]
    assert (copy["folder_id"], copy["content"]) == (folder, "Hi")


async def test_copies_of_a_copy_are_numbered_and_names_are_cut_to_fit(library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("A" * 100)

    first = await service.duplicate_template(requester(), _key(EMBED, template))
    second = await service.duplicate_template(requester(), _key(EMBED, template))

    assert isinstance(first, TemplateKey)
    assert isinstance(second, TemplateKey)
    names = [library_db.rows[("embed", first.id)]["name"], library_db.rows[("embed", second.id)]["name"]]
    assert all(len(name) <= 100 for name in names) and names[0].endswith(" (copy)") and names[1].endswith(" (copy 2)")


async def test_a_template_of_the_server_is_copied_into_the_library_of_the_user_without_its_folder(
    library_db: FakeLibraryDb,
) -> None:
    folder = library_db.add_folder("Ours", user_id=0, guild_id=GUILD)
    template = library_db.add_server_embed("Ours", folder_id=folder)

    copied = await service.duplicate_template(requester(), _key(EMBED, template), scope=PERSONAL)

    assert isinstance(copied, TemplateKey)
    row = library_db.rows[("embed", copied.id)]
    assert (row["user_id"], row["guild_id"], row["folder_id"]) == (USER, 0, None)


async def test_a_copy_for_the_server_needs_the_right_to_manage_it(library_db: FakeLibraryDb) -> None:
    template = library_db.add_embed("Mine")

    assert await service.duplicate_template(requester(), _key(EMBED, template), scope=SERVER) is LibraryError.NO_PERMISSION
    assert isinstance(
        await service.duplicate_template(requester(manages_server=True), _key(EMBED, template), scope=SERVER), TemplateKey
    )


async def test_favourites_and_use_are_kept_per_user(library_db: FakeLibraryDb) -> None:
    template = library_db.add_server_embed("Ours")
    key = _key(EMBED, template)

    assert await service.set_favourite(requester(), key, True) is None
    await service.mark_used(requester(), key)
    await service.mark_used(requester(user_id=OTHER_USER), key)

    mine = {state.template_id: state for state in await library_db.list_states(USER)}
    assert mine[template].favourite
    assert mine[template].last_used_at is not None
    assert not (await library_db.list_states(OTHER_USER))[0].favourite

    await service.mark_used(requester(), _key(EMBED, 99999))  # a template that is gone is not remembered
    assert len(library_db.states) == 2


# ------------------------------------------------------------------ folders


async def test_a_folder_is_created_renamed_and_deleted(library_db: FakeLibraryDb) -> None:
    created = await service.create_folder(requester(), PERSONAL, " Welcome ", "📁")
    assert isinstance(created, int)
    assert library_db.folders[created].name == "Welcome"
    template = library_db.add_embed("A", folder_id=created)

    assert await service.rename_folder(requester(), created, "Rules", "📜") is None
    assert library_db.folders[created].name == "Rules" and library_db.folders[created].emoji == "📜"
    assert await service.delete_folder(requester(), created) is None
    assert created not in library_db.folders
    assert library_db.rows[("embed", template)]["folder_id"] is None


async def test_folder_names_are_checked(library_db: FakeLibraryDb) -> None:
    library_db.add_folder("Welcome")

    assert await service.create_folder(requester(), PERSONAL, "welcome", "📁") is LibraryError.FOLDER_NAME_TAKEN
    assert await service.create_folder(requester(), PERSONAL, "  ", "📁") is LibraryError.FOLDER_NAME_INVALID
    assert await service.create_folder(requester(), PERSONAL, "x" * 51, "📁") is LibraryError.FOLDER_NAME_INVALID
    other = library_db.add_folder("Other")
    assert await service.rename_folder(requester(), other, "Welcome", "📁") is LibraryError.FOLDER_NAME_TAKEN
    assert await service.rename_folder(requester(), other, "", "📁") is LibraryError.FOLDER_NAME_INVALID


@pytest.mark.usefixtures("library_db")
async def test_an_owner_has_a_limited_number_of_folders_so_that_the_folder_dropdown_always_fits() -> None:
    from core.discord_api.limits import BUILT_IN_FOLDER_ENTRIES, MAX_FOLDERS_PER_OWNER

    assert (
        2 * MAX_FOLDERS_PER_OWNER + BUILT_IN_FOLDER_ENTRIES <= 25
    )  # the folders of a user and of a server, and the built-ins
    for number in range(MAX_FOLDERS_PER_OWNER):
        assert isinstance(await service.create_folder(requester(), PERSONAL, f"F{number}", "📁"), int)

    assert await service.create_folder(requester(), PERSONAL, "One more", "📁") is LibraryError.FOLDER_LIMIT
    assert isinstance(
        await service.create_folder(requester(manages_server=True), SERVER, "Ours", "📁"), int
    )  # its own limit


async def test_the_folders_of_somebody_else_cannot_be_seen_or_changed(library_db: FakeLibraryDb) -> None:
    theirs = library_db.add_folder("Theirs", user_id=OTHER_USER)
    ours = library_db.add_folder("Ours", user_id=0, guild_id=GUILD)

    assert await service.rename_folder(requester(), theirs, "Mine", "📁") is LibraryError.FOLDER_NOT_FOUND
    assert await service.delete_folder(requester(), theirs) is LibraryError.FOLDER_NOT_FOUND
    assert await service.rename_folder(requester(), ours, "Mine", "📁") is LibraryError.NO_PERMISSION
    assert await service.delete_folder(requester(), ours) is LibraryError.NO_PERMISSION
    assert await service.create_folder(requester(), SERVER, "Ours 2", "📁") is LibraryError.NO_PERMISSION
    assert await service.delete_folder(requester(manages_server=True), ours) is None
    assert await service.delete_folder(requester(manages_server=True), 99999) is LibraryError.FOLDER_NOT_FOUND

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import Member, TextStyle

from core.db.repositories.interactive_builder.interactive_item_repository import InteractiveItemRecord
from core.enums.language import SupportedLanguage
from features.misc.builder.container.models import ComponentKind
from features.misc.builder.container.session import ContainerBuilderSession
from features.misc.builder.container.util.placement import place_item as place_in_container
from features.misc.builder.container.util.templates import node_to_data, nodes_from_data
from features.misc.builder.container.views import interactive as container_views
from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.placement import place_item as place_in_embed
from features.misc.builder.embed.util.placement import restore_rows, rows_to_data
from features.misc.builder.embed.views import interactive as embed_views
from features.misc.builder.interactive.conditions import CooldownTracker
from features.misc.builder.interactive.draft import (
    DraftKind,
    InteractiveLibrary,
    ItemDraft,
    adopt_forms,
    template_data,
)
from features.misc.builder.interactive.editor.modals import (
    FormLookModal,
    QuestionModal,
    parse_length,
)
from features.misc.builder.interactive.editor.ui import open_action_editor, sendable_problem
from features.misc.builder.interactive.models import (
    Action,
    ActionType,
    Condition,
    ConditionType,
    ConfigProblem,
    FormConfig,
    ItemConfig,
    MessagePayload,
    OptionConfig,
    Question,
    SelectConfig,
    validate_config,
    validate_form_config,
)
from features.misc.builder.interactive.outgoing.variables import render_variables
from features.misc.builder.interactive.persistence import store
from features.misc.builder.interactive.persistence.imports import adopt_stored_forms
from features.misc.builder.interactive.runtime import handlers as runtime
from features.misc.builder.interactive.runtime.executor import ExecutionResult
from tests.interactive.fakes import click_interaction
from tests.interactive.screen_support import AnyView, component_total
from tests.shared_support import reread

LANGUAGE = SupportedLanguage.ENGLISH
GUILD_ID = 1


def _form(library: InteractiveLibrary, title: str = "Application", *, questions: int = 2) -> ItemDraft:
    form = library.new_draft(DraftKind.FORM, label=title)
    form.questions += [Question(f"Question {number}") for number in range(1, questions + 1)]
    return form


def _opener(library: InteractiveLibrary, form: ItemDraft, label: str = "Apply") -> ItemDraft:
    button = library.new_draft(DraftKind.BUTTON, label=label)
    button.config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))
    return button


# ------------------------------------------------------------------ models


def test_a_form_survives_a_round_trip() -> None:
    form = FormConfig(
        title="Application",
        questions=[
            Question("Name?", "your name", required=True),
            Question("Why?", paragraph=True, required=False, min_length=10),
        ],
        actions=[Action(ActionType.REPLY, payload=MessagePayload("{answers}"))],
        conditions=[Condition(ConditionType.ONCE_PER_USER)],
    )

    restored = FormConfig.from_data(form.to_data())

    assert restored == form
    assert FormConfig.from_data("garbage") == FormConfig()
    assert FormConfig.from_data({"title": "x", "questions": [{"label": ""}, 5, {"label": "ok"}]}).questions == [
        Question("ok")
    ]


def test_a_form_is_valid_with_one_to_five_proper_questions() -> None:
    base = FormConfig(title="T", questions=[Question("Q")])
    assert validate_form_config(base) == []

    assert ConfigProblem.NO_QUESTIONS in validate_form_config(FormConfig(title="T"))
    assert ConfigProblem.TOO_MANY_QUESTIONS in validate_form_config(FormConfig(title="T", questions=[Question("Q")] * 6))
    assert ConfigProblem.INVALID_QUESTION in validate_form_config(FormConfig(title="", questions=[Question("Q")]))
    assert ConfigProblem.INVALID_QUESTION in validate_form_config(FormConfig(title="T", questions=[Question("Q" * 46)]))
    assert ConfigProblem.INVALID_QUESTION in validate_form_config(
        FormConfig(title="T", questions=[Question("Q", min_length=9, max_length=3)])
    )


def test_opening_a_form_stands_alone() -> None:
    opens = Action(ActionType.OPEN_FORM, form_id=1)
    reply = Action(ActionType.REPLY, payload=MessagePayload("x"))

    assert validate_config(ItemConfig(actions=[opens])) == []
    assert ConfigProblem.FORM_NOT_ALONE in validate_config(ItemConfig(actions=[opens, Action(ActionType.DELETE_MESSAGE)]))
    assert ConfigProblem.TOO_MANY_RESPONDING_ACTIONS in validate_config(ItemConfig(actions=[opens, reply]))
    assert ConfigProblem.FORM_MISSING in validate_config(ItemConfig(actions=[Action(ActionType.OPEN_FORM)]))
    assert ConfigProblem.NESTED_FORM in validate_config(ItemConfig(actions=[opens]), in_form=True)


def test_once_per_person_belongs_on_the_form_not_on_what_opens_it() -> None:
    opens = [Action(ActionType.OPEN_FORM, form_id=1)]
    once = Condition(ConditionType.ONCE_PER_USER)

    assert ConfigProblem.FORM_OPENER_ONCE in validate_config(ItemConfig(actions=opens, conditions=[once]))
    assert ConfigProblem.FORM_OPENER_ONCE in validate_config(ItemConfig(actions=opens), inherited=[once])
    assert validate_form_config(FormConfig(title="T", questions=[Question("Q")], conditions=[once])) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", (0, 4000)),
        ("500", (0, 500)),
        ("10-500", (10, 500)),
        (" 5 - 20 ", (5, 20)),
        ("0", None),
        ("9-3", None),
        ("x", None),
        ("5000", None),
    ],
)
def test_the_length_of_an_answer_is_parsed(text: str, expected: tuple[int, int] | None) -> None:
    assert parse_length(text) == expected


# ------------------------------------------------------------------ drafts


def test_a_form_draft_survives_a_round_trip() -> None:
    library = InteractiveLibrary()
    form = _form(library)
    form.config.actions.append(Action(ActionType.DM_USER, payload=MessagePayload("thanks")))
    form.config.conditions.append(Condition(ConditionType.ONCE_PER_USER))

    restored = ItemDraft.from_data(5, form.to_data())

    assert restored is not None and restored.is_form
    assert (restored.label, restored.questions) == ("Application", form.questions)
    assert restored.config.actions == form.config.actions and restored.config.conditions == form.config.conditions


def test_removing_a_form_removes_the_actions_that_opened_it() -> None:
    library = InteractiveLibrary()
    form, other = _form(library), _form(library, "Other")
    button = _opener(library, form)
    select = library.new_draft(DraftKind.SELECT)
    select.add_option("A").config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))
    select.add_option("B").config.actions.append(Action(ActionType.OPEN_FORM, form_id=other.id))

    assert library.referenced_forms([button, select]) == [form, other]

    library.remove(form.id)

    assert button.config.actions == []
    assert select.options[0].config.actions == [] and len(select.options[1].config.actions) == 1


def test_stored_actions_point_to_the_rows_of_their_forms() -> None:
    library = InteractiveLibrary()
    form = _form(library)
    button = _opener(library, form)
    form.db_id = 700

    stored = ItemConfig.from_data(button.stored_config_data({form.id: form.db_id}))

    assert stored.actions == [Action(ActionType.OPEN_FORM, form_id=700)]
    assert ItemConfig.from_data(button.stored_config_data({})).actions == []  # a form that was not stored is dropped


def test_a_template_keeps_the_form_of_a_button_inline_and_gives_each_action_its_own() -> None:
    library = InteractiveLibrary()
    form = _form(library)
    first, second = _opener(library, form, "One"), _opener(library, form, "Two")
    data = [template_data(library, first), template_data(library, second)]

    assert set(cast(dict[str, object], data[0]["forms"])) == {str(form.id)}

    fresh = InteractiveLibrary()
    loaded = []
    for entry in data:
        draft = ItemDraft.from_data(0, entry)
        assert draft is not None
        fresh.add(draft)
        adopt_forms(fresh, draft, entry.get("forms"))
        loaded.append(draft)

    forms = fresh.forms()
    assert len(forms) == 2  # a form belongs to one action, so even a template that shared one gives each its own
    assert [draft.config.actions[0].form_id for draft in loaded] == [form.id for form in forms]
    assert all([question.label for question in form.questions] == ["Question 1", "Question 2"] for form in forms)
    assert [fresh.form_owner(form.id)[0] for form in forms] == loaded  # type: ignore[index]


def test_a_template_without_the_form_data_drops_the_action() -> None:
    library = InteractiveLibrary()
    draft = ItemDraft.from_data(
        0,
        {"kind": "button", "label": "x", "config": ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=3)]).to_data()},
    )
    assert draft is not None
    library.add(draft)

    adopt_forms(library, draft, {"3": {"kind": "no such kind"}})

    assert draft.config.actions == [] and library.forms() == []


# ------------------------------------------------------------------ storing


# noinspection PyUnresolvedReferences
@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database calls of `store`, replaced by fakes that number the rows and remember them."""
    state = SimpleNamespace(created=[], updated=[], deleted=[], next_id=100)

    async def create_item(
        _guild_id: int, _creator_id: int, kind: str, data: dict[str, object], _channel_id: object = None
    ) -> int:
        state.next_id += 1
        state.created.append((state.next_id, kind, data))
        return state.next_id

    async def update_item_config(item_id: int, data: dict[str, object]) -> None:
        state.updated.append((item_id, data))

    async def delete_items(ids: object) -> None:
        state.deleted.append(set(ids))  # type: ignore[call-overload]

    monkeypatch.setattr(store, "create_item", create_item)
    monkeypatch.setattr(store, "update_item_config", update_item_config)
    monkeypatch.setattr(store, "delete_items", delete_items)
    return state


async def test_forms_are_stored_before_the_buttons_that_open_them(rows: SimpleNamespace) -> None:
    library = InteractiveLibrary()
    form = _form(library)
    unused = _form(library, "Unused")
    button = _opener(library, form)

    persisted = await store.persist_items(library, [button], guild_id=GUILD_ID, creator_id=2)

    assert [kind for _, kind, _ in rows.created] == ["form", "button"]
    assert form.db_id is not None and button.db_id is not None and unused.db_id is None  # unused forms are not stored
    stored_button = ItemConfig.from_data(rows.created[1][2])
    assert stored_button.actions == [Action(ActionType.OPEN_FORM, form_id=form.db_id)]
    assert persisted.all_ids == [form.db_id, button.db_id]

    await store.rollback(library, persisted)

    assert reread(form.db_id) is None and reread(button.db_id) is None and rows.deleted == [set(persisted.new_ids)]


async def test_a_stored_form_is_updated_not_created_again(rows: SimpleNamespace) -> None:
    library = InteractiveLibrary()
    form = _form(library)
    form.db_id = 50
    button = _opener(library, form)
    button.db_id = 51

    await store.persist_items(library, [button], guild_id=GUILD_ID, creator_id=2)

    assert rows.created == [] and [item for item, _ in rows.updated] == [50, 51]


def _record(item_id: int, kind: str, data: dict[str, object]) -> InteractiveItemRecord:
    return InteractiveItemRecord(
        id=item_id, guild_id=GUILD_ID, creator_id=2, channel_id=3, message_id=4, kind=kind, config_data=data
    )


def test_the_forms_of_an_imported_button_are_taken_over() -> None:
    library = InteractiveLibrary()
    form_record = _record(
        70,
        "form",
        FormConfig(
            title="Application", questions=[Question("Name?")], actions=[Action(ActionType.DELETE_MESSAGE)]
        ).to_data(),
    )
    button = library.new_draft(DraftKind.BUTTON, label="Apply", db_id=71)
    button.config.actions.append(Action(ActionType.OPEN_FORM, form_id=70))
    other = library.new_draft(DraftKind.BUTTON, label="Again", db_id=72)
    other.config.actions.append(Action(ActionType.OPEN_FORM, form_id=70))
    gone = library.new_draft(DraftKind.BUTTON, label="Gone", db_id=73)
    gone.config.actions.append(Action(ActionType.OPEN_FORM, form_id=999))

    for draft in (button, other, gone):
        adopt_stored_forms(library, GUILD_ID, draft, {70: form_record})

    form = library.forms()[0]
    assert len(library.forms()) == 1 and form.db_id == 70 and form.label == "Application"
    assert button.config.actions == other.config.actions == [Action(ActionType.OPEN_FORM, form_id=form.id)]
    assert gone.config.actions == []
    assert library.loaded_db_ids == {70}


# ------------------------------------------------------------------ placeholders


def _member() -> tuple[MagicMock, SimpleNamespace, SimpleNamespace]:
    member = MagicMock(spec=Member)
    member.mention, member.display_name, member.id = "<@5>", "Yannic", 5
    return member, SimpleNamespace(name="Clank HQ"), SimpleNamespace(mention="<#7>")


def test_the_answers_fill_their_placeholders() -> None:
    member, guild, channel = _member()
    answers = [("Name?", "Yannic"), ("Why?", ""), ("Age?", "20")]

    def render(text: str) -> str:
        return render_variables(text, member=member, guild=guild, channel=channel, answers=answers)  # type: ignore[arg-type]

    assert render("{answers}") == "**Name?**\nYannic\n\n**Why?**\n—\n\n**Age?**\n20"
    assert render("{answer.1} / {answer.2} / {answer.3} / {answer.4} / {answer.0}") == "Yannic / — / 20 / — / {answer.0}"
    assert render("{user} says {answer.1}") == "<@5> says Yannic"
    assert render("{answer.1}") != render_variables("{answer.1}", member=member, guild=guild, channel=channel)  # type: ignore[arg-type]


# ------------------------------------------------------------------ runtime


def _interaction(*, roles: list[object] | None = None) -> MagicMock:
    interaction = click_interaction(GUILD_ID, roles)
    interaction.response.send_modal = AsyncMock()
    return interaction


# noinspection PyUnresolvedReferences
@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The database calls of the runtime, replaced by fakes keyed by item id."""
    state = SimpleNamespace(records={}, reserved=set(), used=set(), executed=[], clicks=[], sorted_out=[], broken=False)

    async def get_item(item_id: int) -> InteractiveItemRecord | None:
        return state.records.get(item_id)

    async def reserve_use(item_id: int, key: str, user_id: int) -> bool:
        if (item_id, key, user_id) in state.reserved or (item_id, key, user_id) in state.used:
            return False
        state.reserved.add((item_id, key, user_id))
        return True

    async def has_used(item_id: int, key: str, user_id: int) -> bool:
        return (item_id, key, user_id) in state.used

    async def release_use(item_id: int, key: str, user_id: int) -> None:
        state.reserved.discard((item_id, key, user_id))

    async def execute_actions(click, actions, *, restricted, **_):
        state.executed.append((list(actions), restricted))
        state.clicks.append(click)
        return ExecutionResult(text="ran", broken=state.broken)

    async def drop_impossible_actions(guild: object, item_id: int, message: object) -> bool:
        state.sorted_out.append((guild, item_id, message))
        return True

    async def get_language(_interaction: object) -> SupportedLanguage:
        return LANGUAGE

    monkeypatch.setattr(runtime, "drop_impossible_actions", drop_impossible_actions)
    monkeypatch.setattr(runtime, "get_item", get_item)
    monkeypatch.setattr(runtime, "reserve_use", reserve_use)
    monkeypatch.setattr(runtime, "has_used", has_used)
    monkeypatch.setattr(runtime, "release_use", release_use)
    monkeypatch.setattr(runtime, "execute_actions", execute_actions)
    monkeypatch.setattr(runtime, "get_language", get_language)
    monkeypatch.setattr(runtime, "cooldowns", CooldownTracker())
    return state


def _stored_form(**fields: object) -> InteractiveItemRecord:
    form = FormConfig(
        title="Application",
        questions=[
            Question("Name?", "your name"),
            Question("Why?", paragraph=True, required=False, min_length=5, max_length=300),
        ],
        actions=[Action(ActionType.REPLY, payload=MessagePayload("{answers}"))],
        **fields,  # type: ignore[arg-type]
    )
    return _record(70, "form", form.to_data())


def _opener_record(**conditions: object) -> InteractiveItemRecord:
    config = ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=70)], **conditions)  # type: ignore[arg-type]
    return _record(9, "button", config.to_data())


async def test_a_button_opens_its_form_as_the_first_answer(database: SimpleNamespace) -> None:
    database.records = {9: _opener_record(), 70: _stored_form()}
    interaction = _interaction()

    await runtime.handle_click(interaction, 9)

    interaction.response.defer.assert_not_awaited()  # a modal has to be the first and only answer
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, runtime.FormModal) and modal.custom_id == "iform:70" and modal.title == "Application"
    first, second = (label.component for label in modal.children)  # type: ignore[attr-defined]
    assert [label.text for label in modal.children] == ["Name?", "Why?"]  # type: ignore[attr-defined]
    assert (first.placeholder, first.style, first.required) == ("your name", TextStyle.short, True)
    assert (second.style, second.required, second.min_length, second.max_length) == (TextStyle.paragraph, False, 5, 300)
    assert database.executed == []


async def test_nothing_opens_when_the_form_is_gone_or_empty(database: SimpleNamespace) -> None:
    for records in (
        {9: _opener_record()},
        {9: _opener_record(), 70: _record(70, "form", FormConfig(title="x").to_data())},
        {9: _opener_record(), 70: _record(70, "button", {})},
    ):
        database.records = records
        interaction = _interaction()

        await runtime.handle_click(interaction, 9)

        interaction.response.send_modal.assert_not_awaited()
        assert "isn't set up any more" in interaction.response.send_message.await_args_list[-1].args[0]


async def test_the_restrictions_of_the_opener_and_of_the_form_are_checked_before_opening(database: SimpleNamespace) -> None:
    opener = _opener_record(conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(77,))])
    database.records = {9: opener, 70: _stored_form()}
    interaction = _interaction()
    await runtime.handle_click(interaction, 9)
    interaction.response.send_modal.assert_not_awaited()
    assert "<@&77>" in interaction.response.send_message.await_args_list[-1].args[0]

    database.records = {
        9: _opener_record(),
        70: _stored_form(conditions=[Condition(ConditionType.ROLE_REQUIRED, roles=(88,))]),
    }
    interaction = _interaction()
    await runtime.handle_click(interaction, 9)
    interaction.response.send_modal.assert_not_awaited()
    assert "<@&88>" in interaction.response.send_message.await_args_list[-1].args[0]


async def test_a_form_that_can_only_be_used_once_is_looked_up_when_opening_not_used_up(database: SimpleNamespace) -> None:
    database.records = {9: _opener_record(), 70: _stored_form(conditions=[Condition(ConditionType.ONCE_PER_USER)])}

    opened = _interaction()
    await runtime.handle_click(opened, 9)
    opened.response.send_modal.assert_awaited_once()
    assert database.reserved == set()  # closing the form must not cost the one try

    database.used.add((70, "", 5))
    refused = _interaction()
    await runtime.handle_click(refused, 9)
    refused.response.send_modal.assert_not_awaited()
    assert "once per person" in refused.response.send_message.await_args_list[-1].args[0]


async def test_an_option_of_a_dropdown_can_open_a_form(database: SimpleNamespace) -> None:
    select = SelectConfig(
        options=[
            OptionConfig("o1", ItemConfig(actions=[Action(ActionType.REPLY, payload=MessagePayload("hi"))])),
            OptionConfig("o2", ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=70)])),
        ]
    )
    database.records = {9: _record(9, "select", select.to_data()), 70: _stored_form()}
    interaction = _interaction()

    await runtime.handle_select(interaction, 9, ["o2"])

    interaction.response.send_modal.assert_awaited_once()
    interaction.response.defer.assert_not_awaited()


def _submission(answers: dict[str, str], *, wrapped: bool = False, custom_id: str = "iform:70") -> MagicMock:
    interaction = _interaction()
    interaction.type = discord.InteractionType.modal_submit
    fields = [{"type": 4, "custom_id": key, "value": value} for key, value in answers.items()]
    components = (
        [{"type": 18, "component": field} for field in fields]
        if wrapped
        else [{"type": 1, "components": [field]} for field in fields]
    )
    interaction.data = {"custom_id": custom_id, "components": components}
    return interaction


@pytest.mark.parametrize("wrapped", [False, True])
async def test_a_submitted_form_runs_its_actions_with_the_answers(database: SimpleNamespace, wrapped: bool) -> None:
    database.records = {70: _stored_form()}
    interaction = _submission({"q0": "  Yannic ", "q1": ""}, wrapped=wrapped)

    await runtime.handle_form_submit(interaction)

    interaction.response.defer.assert_awaited_once_with(ephemeral=True)
    actions, restricted = database.executed[0]
    assert actions[0].type is ActionType.REPLY and restricted is False
    assert database.clicks[0].answers == [("Name?", "Yannic"), ("Why?", "")]


async def test_a_form_counts_a_use_only_when_it_is_submitted(database: SimpleNamespace) -> None:
    database.records = {70: _stored_form(conditions=[Condition(ConditionType.ONCE_PER_USER)])}

    first = _submission({"q0": "a"})
    await runtime.handle_form_submit(first)
    second = _submission({"q0": "b"})
    await runtime.handle_form_submit(second)

    assert len(database.executed) == 1 and database.reserved == {(70, "", 5)}
    assert "once per person" in second.followup.send.await_args_list[-1].args[0]


async def test_a_submission_of_a_form_that_is_gone_or_foreign_is_refused(database: SimpleNamespace) -> None:
    for records in ({}, {70: _record(70, "button", {})}):
        database.records = records
        interaction = _submission({"q0": "a"})

        await runtime.handle_form_submit(interaction)

        assert "isn't set up any more" in interaction.response.send_message.await_args_list[-1].args[0]
        assert database.executed == []

    other_server = _stored_form()
    # the record is frozen, so a fresh one (of another server) stands in for it
    database.records = {70: InteractiveItemRecord(70, 999, 2, 3, 4, "form", other_server.config_data)}
    await runtime.handle_form_submit(_submission({"q0": "a"}))
    assert database.executed == []


async def test_other_modals_are_not_ours(database: SimpleNamespace) -> None:
    interaction = _submission({"q0": "a"}, custom_id="embed:something")

    await runtime.handle_form_submit(interaction)

    interaction.response.defer.assert_not_awaited()
    assert database.executed == []


# ------------------------------------------------------------------ editing


def _modal_interaction() -> MagicMock:
    interaction = MagicMock()
    interaction.guild = MagicMock()
    interaction.response.send_modal = AsyncMock()
    return interaction


async def test_adding_the_open_form_action_creates_the_form_of_that_action() -> None:
    library = InteractiveLibrary()
    config = ItemConfig()
    after, open_form = AsyncMock(), AsyncMock()
    interaction = _modal_interaction()

    await open_action_editor(
        interaction, LANGUAGE, config, [], ActionType.OPEN_FORM, None, after, library=library, open_form=open_form
    )

    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    assert isinstance(modal, FormLookModal)
    assert library.forms() == [] and config.actions == []  # nothing exists before the title is given

    modal.title_input = SimpleNamespace(value="Application")  # type: ignore[assignment]
    submitted = MagicMock()
    await modal.on_submit(submitted)

    (form,) = library.forms()
    assert form.label == "Application" and config.actions == [Action(ActionType.OPEN_FORM, form_id=form.id)]
    open_form.assert_awaited_once_with(submitted, form)
    after.assert_not_awaited()


async def test_a_form_without_a_title_is_not_attached() -> None:
    library = InteractiveLibrary()
    config = ItemConfig()
    after, open_form = AsyncMock(), AsyncMock()
    interaction = _modal_interaction()
    await open_action_editor(
        interaction, LANGUAGE, config, [], ActionType.OPEN_FORM, None, after, library=library, open_form=open_form
    )
    modal = interaction.response.send_modal.await_args_list[-1].args[0]
    modal.title_input = SimpleNamespace(value="   ")

    await modal.on_submit(MagicMock())

    assert library.forms() == [] and config.actions == []
    assert "Title Missing" in after.await_args_list[-1].args[1]
    open_form.assert_not_awaited()


async def test_changing_the_open_form_action_goes_straight_to_its_form() -> None:
    library = InteractiveLibrary()
    form = _form(library)
    config = ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=form.id)])
    after, open_form = AsyncMock(), AsyncMock()
    interaction = _modal_interaction()

    await open_action_editor(
        interaction, LANGUAGE, config, [], ActionType.OPEN_FORM, 0, after, library=library, open_form=open_form
    )

    open_form.assert_awaited_once_with(interaction, form)
    interaction.response.send_modal.assert_not_awaited()

    gone = ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=999)])
    after = AsyncMock()
    await open_action_editor(
        _modal_interaction(), LANGUAGE, gone, [], ActionType.OPEN_FORM, 0, after, library=library, open_form=open_form
    )
    assert "Form Not Available" in after.await_args_list[-1].args[1]


async def test_the_open_form_action_is_refused_before_a_form_is_made_when_it_breaks_a_rule() -> None:
    library = InteractiveLibrary()
    cases = [
        (ItemConfig(actions=[Action(ActionType.DELETE_MESSAGE)]), "Only the Form"),
        (ItemConfig(conditions=[Condition(ConditionType.ONCE_PER_USER)]), "Set It on the Form"),
    ]

    for config, expected in cases:
        interaction, after = _modal_interaction(), AsyncMock()
        await open_action_editor(
            interaction, LANGUAGE, config, [], ActionType.OPEN_FORM, None, after, library=library, open_form=AsyncMock()
        )
        assert expected in after.await_args_list[-1].args[1]
        interaction.response.send_modal.assert_not_awaited()
    assert library.forms() == []

    opener = ItemConfig(actions=[Action(ActionType.OPEN_FORM, form_id=1)])
    after = AsyncMock()
    await open_action_editor(
        _modal_interaction(), LANGUAGE, opener, [], ActionType.DELETE_MESSAGE, None, after, library=library
    )
    assert "Only the Form" in after.await_args_list[-1].args[1]
    assert len(opener.actions) == 1


async def test_the_open_form_action_needs_a_screen_to_show_the_form_on() -> None:
    after = AsyncMock()

    await open_action_editor(
        _modal_interaction(), LANGUAGE, ItemConfig(), [], ActionType.OPEN_FORM, None, after, library=InteractiveLibrary()
    )

    assert "Form Not Available" in after.await_args_list[-1].args[1]


async def test_a_form_cannot_open_a_form() -> None:
    library = InteractiveLibrary()
    _form(library)
    after = AsyncMock()

    await open_action_editor(
        _modal_interaction(), LANGUAGE, ItemConfig(), [], ActionType.OPEN_FORM, None, after, library=library, in_form=True
    )

    assert "No Form in a Form" in after.await_args_list[-1].args[1]


async def test_a_question_is_added_validated_and_changed() -> None:
    library = InteractiveLibrary()
    form = library.new_draft(DraftKind.FORM, label="F")
    after = AsyncMock()

    def fill(modal: QuestionModal, **values: str) -> QuestionModal:
        modal.label_input = SimpleNamespace(value=values.get("label", "Why?"))  # type: ignore[assignment]
        modal.hint_input = SimpleNamespace(value=values.get("hint", ""))  # type: ignore[assignment]
        modal.format_input = SimpleNamespace(value=values.get("format", "paragraph"))  # type: ignore[assignment]
        modal.required_input = SimpleNamespace(value=values.get("required", "no"))  # type: ignore[assignment]
        modal.length_input = SimpleNamespace(value=values.get("length", "10-200"))  # type: ignore[assignment]
        return modal

    await fill(QuestionModal(LANGUAGE, form, None, after)).on_submit(MagicMock())
    assert form.questions == [Question("Why?", None, paragraph=True, required=False, min_length=10, max_length=200)]
    assert after.await_args_list[-1].args[1:] == (0, None)

    await fill(QuestionModal(LANGUAGE, form, 0, after), label="Why join?", length="").on_submit(MagicMock())
    assert form.questions[0].label == "Why join?" and form.questions[0].max_length == 4000

    await fill(QuestionModal(LANGUAGE, form, None, after), length="nonsense").on_submit(MagicMock())
    assert len(form.questions) == 1 and "Invalid Question" in after.await_args_list[-1].args[2]

    for number in range(4):
        await fill(QuestionModal(LANGUAGE, form, None, after), label=f"Q{number}").on_submit(MagicMock())
    await fill(QuestionModal(LANGUAGE, form, None, after), label="one too many").on_submit(MagicMock())
    assert len(form.questions) == 5 and "Too Many Questions" in after.await_args_list[-1].args[2]


async def test_a_form_is_created_and_renamed() -> None:
    library = InteractiveLibrary()
    after = AsyncMock()
    modal = FormLookModal(LANGUAGE, library, None, after)
    modal.title_input = SimpleNamespace(value="  Application ")  # type: ignore[assignment]

    await modal.on_submit(MagicMock())

    form = library.forms()[0]
    assert form.label == "Application" and after.await_args_list[-1].args[1:] == (form.id, None)

    rename = FormLookModal(LANGUAGE, library, form, after)
    rename.title_input = SimpleNamespace(value="Join us")  # type: ignore[assignment]
    await rename.on_submit(MagicMock())
    assert form.label == "Join us" and len(library.forms()) == 1

    empty = FormLookModal(LANGUAGE, library, None, after)
    empty.title_input = SimpleNamespace(value="   ")  # type: ignore[assignment]
    await empty.on_submit(MagicMock())
    assert len(library.forms()) == 1 and "Title Missing" in after.await_args_list[-1].args[2]


def test_a_message_with_an_incomplete_form_or_a_multiple_choice_form_dropdown_is_not_sent() -> None:
    library = InteractiveLibrary()
    form = _form(library, questions=0)
    button = _opener(library, form)

    assert "Form Incomplete" in (sendable_problem(LANGUAGE, [button], library) or "")
    form.questions.append(Question("Q"))
    assert sendable_problem(LANGUAGE, [button], library) is None

    select = library.new_draft(DraftKind.SELECT, max_values=2)
    select.add_option("A").config.actions.append(Action(ActionType.OPEN_FORM, form_id=form.id))
    select.add_option("B")
    assert "Choose One at a Time" in (sendable_problem(LANGUAGE, [select], library) or "")
    select.max_values = 1
    assert sendable_problem(LANGUAGE, [select], library) is None


# ------------------------------------------------------------------ screens and templates


def _container_session() -> ContainerBuilderSession:
    return ContainerBuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


def _embed_session() -> BuilderSession:
    return BuilderSession(
        guild_id=1, slashcmd_author_id=2, slashcmd_author=MagicMock(), slashcmd_channel=MagicMock(), language=LANGUAGE
    )


def _assert_valid(view: AnyView) -> None:
    assert component_total(view) <= 40 if isinstance(view, discord.ui.LayoutView) else len(view.children) <= 25
    assert view.to_components()


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_container_screen_of_a_form_builds(language: SupportedLanguage) -> None:
    session = _container_session()
    session.language = language
    form = _form(session.library)
    form.config.actions.append(Action(ActionType.REPLY, payload=MessagePayload("{answers}")))
    button = _opener(session.library, form)
    assert place_in_container(session, button, "new_row:root") is None

    for view in (
        container_views.FormView(session, form.id),
        container_views.FormView(session, form.id, error="oops"),
        container_views.QuestionsView(session, form.id),
        container_views.QuestionsView(session, form.id, active_index=1, error="oops"),
        container_views.ItemActionsView(session, form.id),
        container_views.ItemConditionsView(session, form.id),
        container_views.ItemActionsView(session, button.id),
    ):
        _assert_valid(view)

    session.active_item_id = button.id
    _assert_valid(container_views.InteractiveHubView(session))
    _assert_valid(container_views.QuestionsView(session, _form(session.library, "Empty", questions=0).id))


@pytest.mark.parametrize("language", list(SupportedLanguage))
async def test_every_embed_screen_of_a_form_builds(language: SupportedLanguage) -> None:
    session = _embed_session()
    session.language = language
    form = _form(session.library)
    button = _opener(session.library, form)
    assert place_in_embed(session, button, "new_row") is None

    for view in (
        embed_views.FormView(session, form.id),
        embed_views.FormView(session, form.id, error="oops"),
        embed_views.QuestionsView(session, form.id),
        embed_views.QuestionsView(session, form.id, active_index=1, error="oops"),
        embed_views.ItemActionsView(session, form.id),
        embed_views.ItemActionsView(session, button.id),
        embed_views.ItemConditionsView(session, form.id),
    ):
        _assert_valid(view)

    session.active_item_id = button.id
    _assert_valid(embed_views.InteractiveHubView(session))


def test_a_form_is_never_placed() -> None:
    from features.misc.builder.container.util.placement import placement_options as container_options
    from features.misc.builder.embed.util.placement import placement_options as embed_options

    container, embed = _container_session(), _embed_session()
    container_form, embed_form = _form(container.library), _form(embed.library)

    assert place_in_container(container, container_form, "new_row:root") is not None
    assert place_in_embed(embed, embed_form, "new_row") is not None
    assert container_options(container, container_form) == [] and embed_options(embed, embed_form) == []
    assert container.components[-1].kind is not ComponentKind.ACTION_ROW and embed.button_rows == []


async def test_a_container_template_keeps_the_form_of_a_button() -> None:
    session = _container_session()
    form = _form(session.library)
    first, second = _opener(session.library, form, "One"), _opener(session.library, form, "Two")
    place_in_container(session, first, "new_row:root")
    place_in_container(session, second, f"row:{session.components[-1].id}")
    data = [node_to_data(node, session.library) for node in session.components]

    fresh = _container_session()
    nodes, dropped = nodes_from_data(fresh, data)

    assert dropped == 0
    forms = fresh.library.forms()  # kept although they are not placed anywhere
    assert len(forms) == 2  # a form belongs to one action: the two buttons that shared one each got their own
    buttons = [draft for draft in fresh.library.ordered() if not draft.is_form]
    assert [draft.config.actions for draft in buttons] == [[Action(ActionType.OPEN_FORM, form_id=form.id)] for form in forms]
    assert any(node.kind is ComponentKind.ACTION_ROW for node in nodes)


async def test_embed_template_rows_keep_the_form_of_a_button() -> None:
    session = _embed_session()
    form = _form(session.library)
    button = _opener(session.library, form)
    place_in_embed(session, button, "new_row")

    fresh = _embed_session()
    assert restore_rows(fresh, rows_to_data(session)) == 0

    assert [draft.label for draft in fresh.library.forms()] == ["Application"]
    restored = next(draft for draft in fresh.library.ordered() if not draft.is_form)
    assert restored.config.actions == [Action(ActionType.OPEN_FORM, form_id=fresh.library.forms()[0].id)]


# ------------------------------------------------------------------ a faulty action is sorted out once somebody runs into it


async def test_a_button_whose_form_is_gone_has_that_action_looked_at(database: SimpleNamespace) -> None:
    for records in (
        {9: _opener_record()},  # the form was deleted
        {9: _opener_record(), 70: _record(70, "form", FormConfig(title="x").to_data())},  # it has no questions any more
        {9: _opener_record(), 70: _record(70, "button", {})},  # what is stored there is no form
    ):
        database.records = records
        database.sorted_out.clear()
        interaction = _interaction()

        await runtime.handle_click(interaction, 9)

        assert database.sorted_out == [(interaction.guild, 9, interaction.message)]  # the button that opens it, not the form


async def test_a_button_whose_form_opens_is_left_alone(database: SimpleNamespace) -> None:
    database.records = {9: _opener_record(), 70: _stored_form()}

    await runtime.handle_click(_interaction(), 9)

    assert database.sorted_out == []


async def test_a_form_whose_actions_ran_into_a_fault_is_looked_at_after_it_was_answered(database: SimpleNamespace) -> None:
    database.records = {70: _stored_form()}
    database.broken = True
    interaction = _submission({"q0": "a"})

    await runtime.handle_form_submit(interaction)

    assert database.sorted_out == [(interaction.guild, 70, interaction.message)]  # the form: its actions are what ran
    interaction.followup.send.assert_awaited()


async def test_a_form_whose_actions_went_well_is_left_alone(database: SimpleNamespace) -> None:
    database.records = {70: _stored_form()}

    await runtime.handle_form_submit(_submission({"q0": "a"}))

    assert database.sorted_out == []

from collections.abc import Mapping

import pytest

from core.enums.language import SupportedLanguage
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.designs.custom_check import DesignFinding, DesignProblem, check_design
from features.global_chat.designs.custom_example import example_template
from features.global_chat.designs.custom_variables import REQUIRED, STAND_INS
from features.misc.builder.interactive.models import PayloadKind

ENGLISH = SupportedLanguage.ENGLISH
AVATAR = STAND_INS["{user.avatar}"]
ALL = "{user.name} {sent_by} {server.name} {server.invite} {message}"


def _text(content: str, **fields: object) -> dict[str, object]:
    return {"kind": "text_display", "content": content, **fields}


def _nodes(*data: Mapping[str, object]) -> CustomTemplate:
    return CustomTemplate.of(PayloadKind.CONTAINER, "", [dict(item) for item in data])


def _embeds(*data: Mapping[str, object], content: str = "") -> CustomTemplate:
    return CustomTemplate.of(PayloadKind.EMBED, content, [dict(item) for item in data])


def _found(template: CustomTemplate) -> DesignFinding:
    finding = check_design(template, ENGLISH)
    assert finding is not None
    return finding


@pytest.mark.parametrize("kind", [PayloadKind.CONTAINER, PayloadKind.EMBED])
@pytest.mark.parametrize("language", list(SupportedLanguage))
def test_the_examples_are_designs(kind: PayloadKind, language: SupportedLanguage) -> None:
    assert check_design(example_template(kind, language), language) is None


def test_every_placeholder_may_be_written_in_any_of_its_ways() -> None:
    for invite in ("{server}", "{server.join}"):
        text = f"{{user.name}} {{sent_by}} {{server.name}} {invite} {{message}}"
        assert check_design(_nodes(_text(text, thumbnail_url="{user.avatar_original}")), ENGLISH) is None

    gallery = {"kind": "media_gallery", "items": [{"media_url": AVATAR}]}
    assert check_design(_nodes(_text(ALL), gallery), ENGLISH) is None
    embed = {"description": ALL, "image": {"url": AVATAR}}
    assert check_design(_embeds(embed), ENGLISH) is None
    assert check_design(_embeds({"author": {"name": "a", "icon_url": AVATAR}}, content=ALL), ENGLISH) is None


@pytest.mark.parametrize(
    ("template", "problem", "names"),
    [
        (_nodes(), DesignProblem.EMPTY, ()),
        (_embeds(), DesignProblem.EMPTY, ()),
        (_nodes({"kind": "action_row", "items": []}), DesignProblem.INTERACTIVE, ()),
        (_nodes(_text("{sentby} {sentby} {x}")), DesignProblem.UNKNOWN, ("sentby", "x")),
        (_nodes(_text("{user.avatar}")), DesignProblem.PICTURE_IN_TEXT, ("user.avatar",)),
        (_nodes(_text("{message}{message}{links}{links}")), DesignProblem.DUPLICATE, ("message", "links")),
        (_nodes(_text("{reply} {reply.title}")), DesignProblem.DUPLICATE, ("reply",)),
        (_nodes(_text("{reply.text}{reply}{reply.text}")), DesignProblem.DUPLICATE, ("reply.text", "reply")),
        (_nodes(_text("hello")), DesignProblem.MISSING, tuple(name for name, _ in REQUIRED)),
        (_nodes(_text(ALL)), DesignProblem.MISSING, ("user.avatar",)),
        (
            _nodes(
                _text("`{user.name}` ||{sent_by}|| ```{server.name}``` [x]({server.invite}) {message}", thumbnail_url=AVATAR)
            ),
            DesignProblem.HIDDEN,
            ("user.name", "sent_by", "server.name", "server.invite"),
        ),
        (
            _nodes({"kind": "container", "spoiler": True, "children": [_text(ALL, thumbnail_url=AVATAR)]}),
            DesignProblem.HIDDEN,
            tuple(name for name, _ in REQUIRED),
        ),
        (_nodes(_text(ALL, thumbnail_url=AVATAR, thumbnail_spoiler=True)), DesignProblem.HIDDEN, ("user.avatar",)),
        (
            _nodes(_text(ALL), {"kind": "media_gallery", "items": [{"media_url": AVATAR, "spoiler": True}]}),
            DesignProblem.HIDDEN,
            ("user.avatar",),
        ),
        (_nodes(_text("x" * 3500), _text(ALL, thumbnail_url=AVATAR)), DesignProblem.TOO_LONG, ()),
        (_embeds({"title": ALL, "thumbnail": {"url": AVATAR}}), DesignProblem.TOO_LONG, ()),
        (
            _embeds(
                {"title": "x" * 250, "description": ALL, "thumbnail": {"url": AVATAR}, "footer": {"text": "{user.id}" * 200}}
            ),
            DesignProblem.TOO_LONG,
            (),
        ),
        (
            _embeds(
                {"description": "d" * 2600}, {"description": "d" * 2600}, {"description": ALL, "thumbnail": {"url": AVATAR}}
            ),
            DesignProblem.TOO_LONG,
            (),
        ),
        (
            _embeds({"description": ALL, "thumbnail": {"url": AVATAR}}, *[{"description": "a"} for _ in range(9)]),
            DesignProblem.TOO_MANY,
            (),
        ),
    ],
)
def test_a_template_that_cannot_be_the_design_says_why(
    template: CustomTemplate, problem: DesignProblem, names: tuple[str, ...]
) -> None:
    assert _found(template) == DesignFinding(problem, names)


def test_a_template_with_nothing_to_show_is_empty() -> None:
    embed = {"description": "{links}", "thumbnail": {"url": AVATAR}}
    template = _embeds(embed, content="{user.name}{sent_by}{server.name}{server.invite}")

    assert _found(template).problem is DesignProblem.MISSING
    assert _found(_nodes({"kind": "separator", "visible": True, "spacing": 1})).problem is DesignProblem.EMPTY

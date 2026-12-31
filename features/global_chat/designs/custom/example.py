from discord import SeparatorSpacing

from core.enums.language import SupportedLanguage
from core.i18n.translator import translate
from features.global_chat.common.custom_template import CustomTemplate
from features.global_chat.designs.classic import LINKS_FIELD_NAME
from features.global_chat.designs.custom.variables import STAND_INS
from features.global_chat.designs.shared import PROFILE_URL
from features.global_chat.levels.ranks import RANKS
from features.misc.builder.interactive.models import PayloadKind


def example_template(kind: PayloadKind, language: SupportedLanguage) -> CustomTemplate:
    """The example for the builder of `kind`, its words in `language`."""
    avatar: str = STAND_INS["{user.avatar}"]
    server_icon: str = STAND_INS["{server.icon}"]
    # the embed design has the picture of the rank in front of its name, the container design its sign
    named: str = "{user.rank}" if kind is PayloadKind.EMBED else "{user.rank_emoji} {user.rank}"
    rank: str = translate(language, "global_chat.message.rank", rank=named, level="{user.level}")
    title: str = translate(language, "global_chat.message.title", name="{user.name}")
    colour: int = RANKS[0].colour  # a template has one colour for everybody: the one of the first rank
    if kind is PayloadKind.EMBED:
        # the classic design, part by part (see `classic.render_classic`)
        embed: dict[str, object] = {
            "color": colour,
            "author": {"name": rank, "icon_url": STAND_INS["{user.rank_icon}"]},
            "title": title,
            "url": STAND_INS["{user.profile}"],
            "thumbnail": {"url": avatar},
            "description": "{message}",
            "fields": [
                {"name": "{reply.title}", "value": "{reply.text}", "inline": False},
                {"name": LINKS_FIELD_NAME, "value": "{links}\n\n{server.join}\n-# › {sent_by}", "inline": False},
            ],
            "footer": {"text": "{server.name} {server.stats}\n{server.description}", "icon_url": server_icon},
        }
        return CustomTemplate.of(kind, "", [embed])

    # the container design, component by component (see `container.render_container`)
    profile: str = PROFILE_URL.format(user_id="{user.id}")
    header: dict[str, object] = {
        "kind": "text_display",
        "content": f"-# {rank}\n### [{title}]({profile})\n{{message}}",
        "thumbnail_url": avatar,
    }
    server: dict[str, object] = {
        "kind": "text_display",
        "content": "{server.join}\n\n-# {server.name} {server.stats}\n-# {server.description}",
        "thumbnail_url": server_icon,
    }
    media: dict[str, object] = {"kind": "text_display", "content": "{media}"}
    space: dict[str, object] = {"kind": "separator", "visible": False, "spacing": SeparatorSpacing.small.value}
    shared: dict[str, object] = {"kind": "text_display", "content": "{reply}\n{links}\n-# › {sent_by}"}
    line: dict[str, object] = {"kind": "separator", "visible": True, "spacing": SeparatorSpacing.small.value}
    children: list[dict[str, object]] = [header, media, space, shared, line, server]
    container: dict[str, object] = {"kind": "container", "accent_colour": colour, "children": children}
    return CustomTemplate.of(kind, "", [container])

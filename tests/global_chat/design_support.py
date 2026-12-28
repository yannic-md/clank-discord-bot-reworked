from discord.ui import Container, LayoutView, MediaGallery, Section, TextDisplay, Thumbnail

from features.global_chat.common.stats import ServerStats
from features.global_chat.message_flow.model import ChatAuthor, ChatMessage


def origin(icon: str | None = "https://cdn/icon.png", name: str = "Cool Server") -> ServerStats:
    return ServerStats(1, name, icon, 1234, 3, "All about games")


def chat_message(**fields: object) -> ChatMessage:
    values: dict[str, object] = {
        "message_id": 10,
        "author": ChatAuthor(5, "Alice", "https://cdn/alice.png", "alice_01"),
        "content": "Hello world",
        "origin": origin(),
        "invite_url": "https://discord.gg/abc",
    }
    values.update(fields)
    return ChatMessage(**values)  # type: ignore[arg-type]


def container_of(view: LayoutView) -> Container[LayoutView]:
    (container,) = (child for child in view.children if isinstance(child, Container))
    return container


def text_of(item: object) -> str:
    """The text of a block: a text of its own or the one beside a picture."""
    if isinstance(item, Section):
        item = item.children[0]
    assert isinstance(item, TextDisplay)
    return item.content


def thumbnails(view: LayoutView) -> list[str]:
    """The addresses of the small pictures beside a text."""
    return [child.media.url for child in view.walk_children() if isinstance(child, Thumbnail)]


def galleries_of(view: LayoutView) -> list[MediaGallery[LayoutView]]:
    return [child for child in view.walk_children() if isinstance(child, MediaGallery)]

import io
from dataclasses import dataclass

from discord import Embed, File
from discord.ui import LayoutView, View
from discord.utils import MISSING

from core.enums.global_chat import MessageDesign


@dataclass(frozen=True, slots=True)
class OutgoingFile:
    """A file that goes with a message. The bytes are kept (not a `discord.File`, which is used up by one send): every
    server gets its own upload of them."""

    filename: str
    data: bytes
    description: str | None = None
    spoiler: bool = False

    def to_discord(self) -> File:
        """A new `discord.File` with the bytes - for one upload.

        A file whose name starts with `SPOILER_` is a spoiler. `discord.File` takes that from the name only if it is not told
        `spoiler` at all: it strips the prefix from a file that is told `spoiler=False`, and the picture would arrive
        uncovered. So `spoiler` is only passed when it is `True`.
        """
        return File(
            io.BytesIO(self.data),
            filename=self.filename,
            description=self.description,
            spoiler=True if self.spoiler else MISSING,
        )


@dataclass(frozen=True, slots=True)
class OutgoingMessage:
    """What is sent to a server for one job (the `payload` of a `DeliveryJob`) - the same object serves every server that
    gets the message in the same design and language, so it is built once.

    A message has either `content` (plain design), `embeds` or a `view` (a layout of components); `files` are the
    attachments of the message that embeds and components refer to as `attachment://<filename>`. Without a `username` and
    an `avatar_url` the webhook shows its own name and picture. `design` and `status_avatar` are what is remembered about
    the copy (an edit keeps them).
    """

    content: str | None = None
    view: View | LayoutView | None = None
    embeds: tuple[Embed, ...] = ()
    username: str | None = None
    avatar_url: str | None = None
    files: tuple[OutgoingFile, ...] = ()
    design: MessageDesign | None = None
    """The design the message was made in; `None` for a system message (an announcement), which has none of the servers'."""
    status_avatar: bool = False
    """Whether the message carries the picture of its author with the status on it."""

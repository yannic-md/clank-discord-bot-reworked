from collections.abc import Callable, Sequence

from discord import Attachment, Embed, HTTPException, Interaction

from features.misc.builder.embed.session import BuilderSession
from features.misc.builder.embed.util.embed_ops import non_empty_embeds
from features.misc.builder.embed.validation import append_error, text_limit_problem, text_over_limit
from features.misc.builder.media_check import (
    MediaCheckError,
    MediaPick,
    rejected_text,
    screen_media,
    verify_media,
)
from features.misc.builder.session import with_stand_ins


async def reject(interaction: Interaction, session: BuilderSession, message: str) -> None:
    """Show the main screen again with `message` below it: nothing of what the modal was given is applied."""
    from features.misc.builder.embed.views import EmbedBuilderGUI

    await append_error(interaction, non_empty_embeds(session.embeds), EmbedBuilderGUI(session), message)


async def show_applied(interaction: Interaction, session: BuilderSession, backup: Embed) -> None:
    """Show the main screen with a change that was just made to the active embed (`backup` is the embed as it was before).

    Discord has the last word on a link: if it turns the message down because of it, the change is taken back and the
    reason is shown instead."""
    from features.misc.builder.embed.views import EmbedBuilderGUI, show

    try:
        await show(interaction, EmbedBuilderGUI(session))
    except HTTPException as error:
        problem: str | None = rejected_text(session.language, error)
        if problem is None:
            raise

        session.embeds[session.active_embed_index] = backup
        await reject(interaction, session, problem)


async def reject_text_limit(interaction: Interaction, session: BuilderSession, over: int) -> None:
    """Show the main screen again with the reason why the text was not applied: it is `over` characters too long for
    what Discord takes in one message."""
    await reject(interaction, session, text_limit_problem(session.language, over))


async def apply_with_icon(
    interaction: Interaction,
    session: BuilderSession,
    *,
    removed: int,
    added: int,
    uploads: Sequence[Attachment],
    link: str,
    apply: Callable[[Embed, str | None], object],
) -> None:
    """Finish a modal that sets some text and an icon on the active embed (the author, the footer).

    The text (`added` characters in place of `removed`) has to fit what Discord takes in one message and the icon (an
    upload or a `link`) has to be a picture - if not, nothing is applied and the reason is shown. Otherwise `apply`
    sets both on the active embed (the icon address is `None` without an icon) and the main screen is shown."""
    over: int = text_over_limit(session.embeds, removed=removed, added=added)
    if over:
        await reject_text_limit(interaction, session, over)
        return

    try:
        icon: MediaPick = screen_media(uploads, with_stand_ins(session.hand_over, link))
        icon_urls: list[str] = await verify_media(interaction, icon)
    except MediaCheckError as failure:
        await reject(interaction, session, failure.text(session.language))
        return

    embed: Embed = session.active_embed
    backup: Embed = embed.copy()
    apply(embed, icon_urls[0] if icon_urls else None)
    await show_applied(interaction, session, backup)

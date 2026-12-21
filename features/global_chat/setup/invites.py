from discord import Client, HTTPException, NotFound

from features.global_chat.common.channels import WebhookChannel


async def ensure_invite(client: Client, channel: WebhookChannel, existing_code: str | None) -> str | None:
    """The code of a permanent invite to the server: the stored one if it still works, otherwise a new one.

    The invite is only a convenience (the "Join server" buttons), so a failure is no reason to fail the setup: `None` is
    returned and the buttons are left out.
    """
    if existing_code:
        try:
            return (await client.fetch_invite(existing_code, with_counts=False)).code
        except NotFound:
            pass  # expired or deleted: make a new one
        except HTTPException:
            return existing_code  # Discord is not answering - do not replace an invite that may be fine

    try:
        invite = await channel.create_invite(max_age=0, max_uses=0, unique=False, reason="Global-Chat setup")
    except HTTPException:
        return None
    return str(invite.code)

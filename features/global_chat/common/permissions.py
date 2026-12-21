from discord import Client, ClientUser, Member, Permissions, Thread
from discord.abc import GuildChannel
from discord.utils import oauth_url

# What the bot needs in the Global-Chat channel, in the order the checklist of the setup shows it. Every one is a flag of
# `discord.Permissions`; `errors.permissions.<flag>` holds its display name.
SETUP_PERMISSIONS: tuple[str, ...] = (
    "view_channel",
    "send_messages",
    "read_message_history",
    "manage_webhooks",  # the webhook the chat is sent through
    "manage_messages",  # the message of the user is deleted after it was passed on
    "external_emojis",
    "attach_files",
    "embed_links",
    "manage_channels",  # the description of the channel with the live statistics
    "create_instant_invite",  # the permanent invite behind the "Join server" buttons
)


def required_permissions(channel: GuildChannel | Thread) -> tuple[str, ...]:
    """What the bot needs in `channel`: in a thread the permission to send messages is a different one, and the description
    of the channel (`manage_channels`) does not exist."""
    if not isinstance(channel, Thread):
        return SETUP_PERMISSIONS
    return tuple(
        "send_messages_in_threads" if name == "send_messages" else name
        for name in SETUP_PERMISSIONS
        if name != "manage_channels"
    )


def missing_permissions(channel: GuildChannel | Thread, member: Member) -> list[str]:
    """The permissions the bot needs in `channel` (see `required_permissions`) that `member` does not have."""
    granted = channel.permissions_for(member)
    return [name for name in required_permissions(channel) if not getattr(granted, name)]


def bot_invite_url(client_id: int) -> str:
    """The link to add the bot to a server, with the permissions the Global-Chat needs."""
    permissions: Permissions = Permissions.none()
    for name in SETUP_PERMISSIONS:
        setattr(permissions, name, True)
    return oauth_url(client_id, permissions=permissions, scopes=("bot", "applications.commands"))


def own_invite_url(client: Client) -> str | None:
    """The link to add the bot to a server, or `None` while the bot does not know who it is (it is not ready yet)."""
    user: ClientUser | None = client.user
    return bot_invite_url(user.id) if user is not None else None

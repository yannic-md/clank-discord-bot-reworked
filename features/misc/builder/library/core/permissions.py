from dataclasses import dataclass

from discord import Member


@dataclass(frozen=True, slots=True)
class Requester:
    """Who asks something of the library, and in which server - and what they may do with the templates of the server.

    Everybody may use their own templates. What they may do with those of the server is decided here and nowhere else,
    so that the team levels of the security system (#58) can take over when they exist.
    """

    user_id: int
    guild_id: int
    manages_server: bool
    """Whether they may create, replace, rename, move and delete the templates and folders of the server."""

    @classmethod
    def of(cls, member: Member) -> Requester:
        """The requester a member of a server is."""
        return cls(user_id=member.id, guild_id=member.guild.id, manages_server=can_edit_server_library(member))


def can_edit_server_library(member: Member) -> bool:
    """Whether the member may change the library of the server: its templates and its folders. Using them is open to
    whoever may use the builders (`Manage Messages`)."""
    # TODO(team-levels): ask the team level of #58 here instead, once there is one.
    return member.guild_permissions.manage_guild

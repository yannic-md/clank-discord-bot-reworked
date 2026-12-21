from discord import Member

from core.setup.dotenv import HOME_GUILD_ID


def is_global_team(member: Member) -> bool:
    """Whether somebody belongs to the Global-Team - and so may do what only the team may (replace the rules, ...).

    This is a stand-in until the Global-Team system exists (#39): the team is the administrators of the home server (the
    server of `HOME_GUILD_ID` in the `.env`). It is deliberately not "an administrator of any connected server" - the
    rules and everything else the team decides are valid for all of them.

    TODO(global-team): ask the roles (Mod/Admin) of the external team server here instead, once #39 exists - this is the one
    place to change. Every team feature calls it, and checks it again for every click, so nothing else has to follow.
    """
    return str(member.guild.id) == HOME_GUILD_ID and member.guild_permissions.administrator

from core.db.repositories.global_chat.user_repository import list_status_avatar_opt_outs


class UserPreferences:
    """The settings of the users that the messages need. There is no command to change them yet (see the user settings of
    the Global-Chat); a user that switched the online status off has it stored in the database."""

    # TODO(nicknames, #30): the nickname system must not allow a name Discord refuses for a webhook message - one that
    #  contains "discord", "clyde" or ```, or is "everyone" / "here" - and has to reject it with an error message. Until then
    #  the plain design leaves those parts out (`designs.plain`: a name that is nothing else becomes the account name).

    def __init__(self) -> None:
        """Start with nobody having chosen anything (see `load`)."""
        self.without_status_avatar: set[int] = set()

    async def load(self) -> None:
        """Remember what the database knows."""
        self.without_status_avatar = set(await list_status_avatar_opt_outs())

    def wants_status_avatar(self, user_id: int) -> bool:
        """Whether the picture of a user may show their online status (it does unless they switched it off)."""
        return user_id not in self.without_status_avatar

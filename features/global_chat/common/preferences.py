from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import datetime, timedelta

from core.db.repositories.global_chat.user_repository import (
    UserSettings,
    UserToggle,
    list_user_settings,
    reset_user_nickname,
    set_user_card_colour,
    set_user_message_colour,
    set_user_nickname,
    set_user_rank_name,
    set_user_toggle,
)
from features.global_chat.common.ids import utc_now
from features.global_chat.common.nicknames import (
    NicknameProblem,
    nickname_key,
    nickname_problem,
    normalise_nickname,
    rank_name_problem,
)
from features.global_chat.config import NICKNAME_CHANGE_WAIT_DAYS
from features.global_chat.message_flow.model import ChatAuthor


def default_nickname_wait(_user_id: int) -> timedelta:
    """How long a user waits between two nicknames."""
    return timedelta(days=NICKNAME_CHANGE_WAIT_DAYS)


class UserPreferences:
    """The settings of the users: the messages need them (so they are in memory), and `/global-chat` changes them.

    Only users who changed something are kept; everybody else has the settings of `UserSettings`.
    """

    def __init__(self, *, clock: Callable[[], datetime] = utc_now) -> None:
        """Start with nobody having chosen anything (see `load`)."""
        self.settings: dict[int, UserSettings] = {}
        self._owners: dict[str, int] = {}
        """Who has which nickname, by `nickname_key`."""
        self._clock: Callable[[], datetime] = clock
        # TODO(word filter, #41): add its check of a nickname here.
        self.nickname_checks: list[Callable[[str], bool]] = []
        """Each is asked with a new nickname or name of a rank and returns `False` to turn it down."""
        self.nickname_wait: Callable[[int], timedelta] = default_nickname_wait
        """How long a user (by ID) waits between two nicknames (the runtime shortens it for the ranks that have this)."""

    async def load(self) -> None:
        """Remember what the database knows."""
        self.settings = {settings.user_id: settings for settings in await list_user_settings()}
        self._owners = {}
        for settings in self.settings.values():
            nickname: str | None = settings.nickname
            if nickname is not None:
                self._owners[nickname_key(nickname)] = settings.user_id

    #
    #                                       READING
    #

    def of(self, user_id: int) -> UserSettings:
        """The settings of a user."""
        return self.settings.get(user_id) or UserSettings(user_id)

    def wants_status_avatar(self, user_id: int) -> bool:
        """Whether the picture of a user may show their online status (it does unless they switched it off)."""
        return self.of(user_id).status_avatar

    def wants_mention_dm(self, user_id: int) -> bool:
        """Whether a user is told by direct message when somebody mentions them."""
        return self.of(user_id).mention_dm

    def nicknames(self, user_ids: Iterable[int]) -> dict[int, str]:
        """The nicknames of those of `user_ids` that have one."""
        found: dict[int, str] = {}
        for user_id in user_ids:
            nickname: str | None = self.of(user_id).nickname
            if nickname is not None:
                found[user_id] = nickname
        return found

    def as_shown(self, author: ChatAuthor) -> ChatAuthor:
        """`author` as the chat shows them: with their nickname, with or without the link to their profile, with the
        colour they chose and what they call their rank."""
        settings: UserSettings = self.of(author.user_id)
        author = replace(
            author, profile_link=settings.profile_link, colour=settings.message_colour, rank_name=settings.rank_name
        )
        nickname: str | None = settings.nickname
        if nickname is None:
            return author

        # (who sent the message is always said with the account name - `name` is used where that is not known)
        return replace(author, name=nickname, username=author.username or author.name, nicknamed=True)

    def next_nickname_change(self, user_id: int) -> datetime | None:
        """From when on (UTC) a user may choose a nickname again, `None` if they may now."""
        changed_at: datetime | None = self.of(user_id).nickname_changed_at
        if changed_at is None:
            return None
        ready: datetime = changed_at + self.nickname_wait(user_id)
        return ready if ready > self._clock() else None

    #
    #                                       CHANGING
    #

    async def set_toggle(self, user_id: int, toggle: UserToggle, enabled: bool) -> None:
        """Switch a setting of a user on or off, for good."""
        await set_user_toggle(user_id, toggle, enabled)

        settings: UserSettings = self.of(user_id)
        if toggle is UserToggle.PROFILE_LINK:
            self.settings[user_id] = replace(settings, profile_link=enabled)
        elif toggle is UserToggle.STATUS_AVATAR:
            self.settings[user_id] = replace(settings, status_avatar=enabled)
        else:
            self.settings[user_id] = replace(settings, mention_dm=enabled)

    async def set_card_colour(self, user_id: int, colour: int | None) -> None:
        """Give the level card of a user another colour, for good (`None`: the usual one)."""
        await set_user_card_colour(user_id, colour)
        self.settings[user_id] = replace(self.of(user_id), card_colour=colour)

    async def set_message_colour(self, user_id: int, colour: int | None) -> None:
        """Give the bar of the messages of a user another colour, for good (`None`: the one of their rank)."""
        await set_user_message_colour(user_id, colour)
        self.settings[user_id] = replace(self.of(user_id), message_colour=colour)

    async def set_rank_name(self, user_id: int, text: str) -> NicknameProblem | None:
        """Call the rank of a user what they asked for, for good (nothing but spaces: the name of the rank again); returns
        why not, if it cannot be called that. Whether their rank lets them is for the caller to ask."""
        name: str = normalise_nickname(text)
        if name:
            problem: NicknameProblem | None = rank_name_problem(name)
            if problem is not None:
                return problem
            if not all(allowed(name) for allowed in self.nickname_checks):
                return NicknameProblem.BLOCKED

        await set_user_rank_name(user_id, name or None)
        self.settings[user_id] = replace(self.of(user_id), rank_name=name or None)
        return None

    async def set_nickname(self, user_id: int, text: str) -> NicknameProblem | None:
        """Give a user the nickname they asked for; returns why not, if they cannot have it."""
        settings: UserSettings = self.of(user_id)
        if settings.nickname_locked:
            return NicknameProblem.LOCKED

        name: str = normalise_nickname(text)
        if name == settings.nickname:
            return None
        if self.next_nickname_change(user_id) is not None:
            return NicknameProblem.WAIT

        problem: NicknameProblem | None = nickname_problem(name)
        if problem is not None:
            return problem
        if not all(allowed(name) for allowed in self.nickname_checks):
            return NicknameProblem.BLOCKED

        key: str = nickname_key(name)
        if self._owners.get(key, user_id) != user_id:
            return NicknameProblem.TAKEN
        changed_at: datetime = self._clock()
        if not await set_user_nickname(user_id, name, key, changed_at):
            return NicknameProblem.TAKEN

        self._release(user_id)
        self._owners[key] = user_id
        self.settings[user_id] = replace(self.of(user_id), nickname=name, nickname_changed_at=changed_at)
        return None

    async def reset_nickname(self, user_id: int) -> NicknameProblem | None:
        """Show a user with their Discord name again; returns why not, if that is not possible."""
        settings: UserSettings = self.of(user_id)
        if settings.nickname_locked:
            return NicknameProblem.LOCKED
        if settings.nickname is None:
            return None

        await reset_user_nickname(user_id)
        self._release(user_id)
        self.settings[user_id] = replace(self.of(user_id), nickname=None)
        return None

    def _release(self, user_id: int) -> None:
        """The nickname a user has is free for others."""
        nickname: str | None = self.of(user_id).nickname
        if nickname is not None:
            self._owners.pop(nickname_key(nickname), None)

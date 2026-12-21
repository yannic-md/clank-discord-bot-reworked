import time
from collections.abc import Callable

from features.global_chat.config import COOLDOWN_PRUNE_EVERY, SERVER_COOLDOWN_SECONDS, USER_COOLDOWN_SECONDS


class KeyedCooldown:
    """A cooldown per key (a user, a server): once started, a key has to wait before it may do it again.

    In memory only - the message path never waits for a database. Keys whose time ran out are forgotten from time to time.
    """

    def __init__(self, seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        """Create the cooldown; `seconds` is how long a key waits, `clock` the time in seconds (monotonic)."""
        self.seconds: float = seconds
        self._clock: Callable[[], float] = clock
        self._until: dict[int, float] = {}
        self._checks: int = 0

    def remaining(self, key: int) -> float:
        """How many seconds `key` still has to wait (0 if it may go)."""
        self._checks += 1
        if self._checks >= COOLDOWN_PRUNE_EVERY:
            self.prune()

        return max(0.0, self._until.get(key, 0.0) - self._clock())

    def start(self, key: int, seconds: float | None = None) -> None:
        """Start the cooldown of `key` (for `seconds`, `self.seconds` by default)."""
        self._until[key] = self._clock() + (self.seconds if seconds is None else seconds)

    def prune(self) -> None:
        """Forget every key whose time ran out."""
        self._checks = 0
        now: float = self._clock()
        self._until = {key: until for key, until in self._until.items() if until > now}

    def __len__(self) -> int:
        """How many keys are remembered."""
        return len(self._until)


class MessageCooldowns:
    """The cooldowns of the Global-Chat: a small one per user and an even smaller one per server, so one user or one
    server cannot flood the chat and the delivery queue.

    A rank can shorten the cooldown of a user (`user_factor`), the Global-Team is exempt.
    """

    def __init__(
        self,
        user_seconds: float = USER_COOLDOWN_SECONDS,
        server_seconds: float = SERVER_COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create the cooldowns; the defaults are the ones of `features.global_chat.config`."""
        self.users: KeyedCooldown = KeyedCooldown(user_seconds, clock)
        self.servers: KeyedCooldown = KeyedCooldown(server_seconds, clock)

    def acquire(self, user_id: int, guild_id: int, *, user_factor: float = 1.0, exempt: bool = False) -> float:
        """Let a message of a user from a server pass - or tell how long it has to wait.

        Returns 0.0 if the message may pass (the cooldowns of the user and the server start then), otherwise the seconds
        until it may. A message that does not pass starts nothing. `user_factor` scales the cooldown of the user (0.8 =
        20 % shorter), `exempt` lets the message pass without any cooldown.
        """
        if exempt:
            return 0.0

        wait: float = max(self.users.remaining(user_id), self.servers.remaining(guild_id))
        if wait > 0:
            return wait

        self.users.start(user_id, self.users.seconds * user_factor)
        self.servers.start(guild_id)
        return 0.0

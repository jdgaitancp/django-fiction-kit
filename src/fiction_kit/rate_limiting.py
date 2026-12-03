"""Named rate limiters, like Laravel's ``RateLimiter::for()`` and ``Limit``.

Define limiters once, e.g. in an ``AppConfig.ready()``::

    from fiction_kit.rate_limiting import Limit, rate_limiter

    rate_limiter.define("backups", lambda job: Limit.per_hour(1).by(job.user.pk))

then use them in a job's ``middleware()`` with ``RateLimited("backups")``.

Counts live in Django's ``default`` cache, in fixed windows aligned to the clock (a
per-minute limit resets at each minute). Counting is atomic (``cache.incr``), so concurrent
workers can't exceed a limit; the cache must be shared by every worker.
"""

import dataclasses
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from django.core.cache import cache

from fiction_kit.support.cache_keys import hashed_key
from fiction_kit.support.config import unknown_name_message
from fiction_kit.support.validation import check_int

if TYPE_CHECKING:
    from fiction_kit.queue.jobs import Job

RATE_NAMESPACE = "fiction:rate"
# Laravel's RateLimited middleware releases a job 3 s after the window resets.
RELEASE_PADDING = 3
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
SECONDS_PER_DAY = 86_400


@dataclass(frozen=True, slots=True)
class Limit:
    """At most ``max_attempts`` per ``decay_seconds``, counted separately per ``key``.
    ``max_attempts`` is ``None`` for ``Limit.none()``."""

    max_attempts: int | None
    decay_seconds: int
    key: str = ""

    @classmethod
    def _of(cls, max_attempts: int, decay_seconds: int) -> Self:
        check_int("Limit max_attempts", max_attempts, minimum=1)
        return cls(max_attempts, decay_seconds)

    @classmethod
    def per_second(cls, max_attempts: int) -> Self:
        return cls._of(max_attempts, 1)

    @classmethod
    def per_minute(cls, max_attempts: int) -> Self:
        return cls._of(max_attempts, SECONDS_PER_MINUTE)

    @classmethod
    def per_minutes(cls, decay_minutes: int, max_attempts: int) -> Self:
        minutes = check_int("Limit decay_minutes", decay_minutes, minimum=1)
        return cls._of(max_attempts, minutes * SECONDS_PER_MINUTE)

    @classmethod
    def per_hour(cls, max_attempts: int) -> Self:
        return cls._of(max_attempts, SECONDS_PER_HOUR)

    @classmethod
    def per_day(cls, max_attempts: int) -> Self:
        return cls._of(max_attempts, SECONDS_PER_DAY)

    @classmethod
    def none(cls) -> Self:
        """No limit."""
        return cls(None, 0)

    def by(self, key: str | int) -> Self:
        """Count separately per ``key``, e.g. a user's pk."""
        if not isinstance(key, str | int) or isinstance(key, bool):
            raise TypeError(f"Limit.by() key must be a str or int, got {type(key).__name__}.")
        return dataclasses.replace(self, key=str(key))


type LimitCallback = Callable[["Job"], Limit | Sequence[Limit]]


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._limiters: dict[str, LimitCallback] = {}
        self._clock = clock

    def define(self, name: str, callback: LimitCallback) -> None:
        """Define (or replace) the limiter ``name``. ``callback`` gets the job and returns a
        ``Limit`` or a list of them."""
        if not isinstance(name, str):
            raise TypeError(f"A rate limiter name must be a str, got {type(name).__name__}.")
        if not name:
            raise ValueError("A rate limiter name must not be empty.")
        if not callable(callback):
            raise TypeError(
                f"Rate limiter {name!r} needs a callable, got {type(callback).__name__}."
            )
        self._limiters[name] = callback

    def attempt(self, name: str, job: "Job") -> float | None:
        """Count one attempt of ``job`` against limiter ``name``. Returns ``None`` if it may
        run, or the seconds until the window that blocks it resets."""
        now = self._clock()
        windows = [
            _Window(name, limit.key, limit.max_attempts, limit.decay_seconds, now)
            for limit in self._limits(name, job)
            if limit.max_attempts is not None  # Limit.none(): nothing to count
        ]
        # Check every limit before counting any, so a blocked job uses up none of them.
        for window in windows:
            if window.count() >= window.max_attempts:
                return window.available_in
        for window in windows:
            # Another worker may have taken the last slot since the check.
            if window.hit() > window.max_attempts:
                return window.available_in
        return None

    def _limits(self, name: str, job: "Job") -> list[Limit]:
        try:
            callback = self._limiters[name]
        except KeyError:
            # Unlike Laravel, which runs the job unlimited: a typo must not disable a limit.
            raise ValueError(
                unknown_name_message(name, list(self._limiters), what="rate limiter")
            ) from None
        result = callback(job)
        limits = [result] if isinstance(result, Limit) else result
        if not isinstance(limits, list | tuple) or not all(isinstance(x, Limit) for x in limits):
            raise TypeError(
                f"The rate limiter {name!r} must return a Limit or a list of them, "
                f"got {type(result).__name__}."
            )
        return list(limits)


class _Window:
    """The current fixed window of one limit: its counter key and when it resets."""

    def __init__(self, name: str, key: str, max_attempts: int, decay: int, now: float) -> None:
        self.max_attempts = max_attempts
        self.decay = decay
        index = math.floor(now / decay)
        self.available_in = (index + 1) * decay - now
        self.key = hashed_key(RATE_NAMESPACE, name, key, str(decay), str(index))

    def count(self) -> int:
        value = cache.get(self.key, 0)
        return value if isinstance(value, int) else 0

    def hit(self) -> int:
        """Add one to the counter and return the new count."""
        # The counter outlives its window by up to one decay; it's never read after that.
        cache.add(self.key, 0, timeout=self.decay)
        try:
            return cache.incr(self.key)
        except ValueError:
            # The counter expired between add() and incr(): start it again.
            cache.add(self.key, 0, timeout=self.decay)
            return cache.incr(self.key)


rate_limiter = RateLimiter()

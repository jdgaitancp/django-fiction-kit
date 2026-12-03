"""Job middleware, like Laravel's ``Illuminate\\Queue\\Middleware``.

A job lists its middleware in ``middleware()``; each one wraps the rest of the pipeline and
the job's ``handle()``. Locks and counters live in Django's ``default`` cache, which must be
shared by every worker (e.g. ``RedisCache``): a per-process cache such as ``LocMemCache``
can't stop two workers from overlapping.
"""

import secrets
from collections.abc import Callable
from typing import Protocol, Self

from django.core.cache import cache

from fiction_kit import rate_limiting
from fiction_kit.queue.celery_config import hard_time_limit
from fiction_kit.queue.execution import attempt_time_limit
from fiction_kit.queue.jobs import Job
from fiction_kit.queue.payload import JOB_KIND
from fiction_kit.support.cache_keys import hashed_key
from fiction_kit.support.importing import class_path
from fiction_kit.support.validation import check_int

OVERLAP_NAMESPACE = "fiction:overlap"
# Bytes of randomness identifying a lock's owner.
LOCK_OWNER_BYTES = 16


class JobMiddleware(Protocol):
    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        """Run ``next_(job)`` to continue, or return without calling it to skip the job,
        or call ``job.release(delay)`` to try again later."""


class WithoutOverlapping:
    """Run at most one job per key at a time; an overlapping job is released (or dropped).

    The lock is per job class unless ``shared()``. It expires after the attempt's time limit
    plus a grace period (or ``expire_after()``), so a crashed worker can't hold it forever;
    with no time limit at all it never expires.
    """

    def __init__(self, key: str | int = "") -> None:
        if not isinstance(key, str | int) or isinstance(key, bool):
            raise TypeError(
                f"WithoutOverlapping key must be a str or int, got {type(key).__name__}."
            )
        self.key = str(key)
        self._release_after: int | None = 0
        self._expire_after: int | None = None
        self._shared = False

    def release_after(self, seconds: int) -> Self:
        """Release an overlapping job for ``seconds`` (default 0) instead of at once."""
        self._release_after = check_int("WithoutOverlapping.release_after()", seconds, minimum=0)
        return self

    def expire_after(self, seconds: int) -> Self:
        """Let the lock expire after ``seconds``, whatever the attempt's time limit."""
        self._expire_after = check_int("WithoutOverlapping.expire_after()", seconds, minimum=1)
        return self

    def dont_release(self) -> Self:
        """Drop an overlapping job instead of releasing it. It isn't recorded as failed."""
        self._release_after = None
        return self

    def shared(self) -> Self:
        """Share the lock across job classes that use the same key."""
        self._shared = True
        return self

    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        owner_scope = "" if self._shared else class_path(type(job), kind=JOB_KIND)
        lock_key = hashed_key(OVERLAP_NAMESPACE, owner_scope, self.key)
        owner = secrets.token_hex(LOCK_OWNER_BYTES)
        if not cache.add(lock_key, owner, timeout=self._lock_timeout()):
            if self._release_after is not None:
                job.release(self._release_after)
            return
        try:
            next_(job)
        finally:
            # Only free our own lock: if it expired mid-run, another worker may hold it now.
            # Django's cache has no compare-and-delete, so there's a tiny window between the
            # check and the delete; the expiry keeps it from mattering for long.
            if cache.get(lock_key) == owner:
                cache.delete(lock_key)

    def _lock_timeout(self) -> int | None:
        if self._expire_after is not None:
            return self._expire_after
        limit = attempt_time_limit()
        # None means "never expire" to Django's cache, matching an attempt with no limit.
        return None if limit is None else hard_time_limit(limit)


class RateLimited:
    """Limit jobs by a named rate limiter (``fiction_kit.rate_limiting.rate_limiter``); a job
    over the limit is released until its window resets (or dropped)."""

    def __init__(self, limiter: str) -> None:
        if not isinstance(limiter, str) or not limiter:
            raise TypeError("RateLimited needs a rate limiter name, a non-empty str.")
        self.limiter = limiter
        self._release = True

    def dont_release(self) -> Self:
        """Drop a job over the limit instead of releasing it. It isn't recorded as failed."""
        self._release = False
        return self

    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        # Looked up at run time, so limiters defined after this middleware was built count.
        wait = rate_limiting.rate_limiter.attempt(self.limiter, job)
        if wait is None:
            next_(job)
        elif self._release:
            job.release(wait + rate_limiting.RELEASE_PADDING)

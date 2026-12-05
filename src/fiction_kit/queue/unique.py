"""Unique jobs, like Laravel's ``ShouldBeUnique`` and ``ShouldBeUniqueUntilProcessing``.

A unique job takes a lock in Django's ``default`` cache when it's sent: while the lock is
held, an identical job (same class and ``unique_id()``) isn't sent again. The lock is taken
when the job is actually sent, so after the commit for ``after_commit`` jobs: a rolled-back
transaction never leaves one behind. Its key and owner token are signed into the payload,
and the worker frees it once the job is done (or, for ``ShouldBeUniqueUntilProcessing``,
just before it runs). Only the dispatch that took a lock frees it.
"""

from fiction_kit.queue.payload import JOB_KIND, UniqueLock
from fiction_kit.support import cache_locks
from fiction_kit.support.cache_keys import hashed_key
from fiction_kit.support.importing import class_path

UNIQUE_NAMESPACE = "fiction:unique"


class ShouldBeUnique:
    """Mix into a ``Job`` (``class SyncReport(ShouldBeUnique, Job)``) to keep at most one
    such job queued or running per ``unique_id()``."""

    unique_for: int = 0
    """Seconds after which the lock expires even if the job hasn't finished. ``0``: never,
    like Laravel."""

    def unique_id(self) -> str | int:
        """What makes two jobs of this class identical. The default, ``""``, makes the class
        itself unique."""
        return ""


class ShouldBeUniqueUntilProcessing(ShouldBeUnique):
    """Unique only until the job starts: its lock is freed just before it runs, so another
    one can be queued while it's processing."""


def lock_for(job: object) -> UniqueLock | None:
    """A new lock for ``job``, or ``None`` if it isn't unique. Raises ``TypeError`` if
    ``unique_id()`` returns something other than a str or int."""
    if not isinstance(job, ShouldBeUnique):
        return None
    label = class_path(type(job), kind=JOB_KIND)
    unique_id: object = job.unique_id()
    if not isinstance(unique_id, str | int) or isinstance(unique_id, bool):
        raise TypeError(
            f"{label}.unique_id() must return a str or int, got {type(unique_id).__name__}."
        )
    key = hashed_key(UNIQUE_NAMESPACE, label, str(unique_id))
    return UniqueLock(key=key, owner=cache_locks.new_owner())


def acquire(lock: UniqueLock, unique_for: int) -> bool:
    """Take ``lock``; ``False`` if an identical job already holds it."""
    return cache_locks.acquire(lock.key, lock.owner, timeout=unique_for or None)


def release(lock: UniqueLock | None) -> None:
    """Free ``lock`` if this dispatch still holds it."""
    if lock is not None:
        cache_locks.release(lock.key, lock.owner)

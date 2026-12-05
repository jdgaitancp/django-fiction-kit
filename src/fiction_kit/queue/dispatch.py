"""``PendingDispatch``: options for one dispatch, then ``dispatch()`` sends the job.

Laravel sends a job when its ``PendingDispatch`` is destroyed, so options may follow
``dispatch()``. Python has no reliable destructor, so here ``dispatch()`` comes last.
"""

import datetime
import functools
import logging
from collections.abc import Callable
from typing import Self

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from fiction_kit import conf
from fiction_kit.queue import execution, unique
from fiction_kit.queue.celery_config import hard_time_limit
from fiction_kit.queue.connections import SendOptions, get_connection
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.jobs import Job, check_options
from fiction_kit.queue.payload import JOB_KIND, UniqueLock, sign_job
from fiction_kit.support.durations import duration_seconds
from fiction_kit.support.importing import class_path

logger = logging.getLogger(__name__)

type Delay = int | float | datetime.timedelta | datetime.datetime


class PendingDispatch:
    """A job plus the options for dispatching it. ``on_queue()``, ``on_connection()``,
    ``after_commit()`` and ``before_commit()`` set the job's own options, so the worker sees
    them too; ``delay()`` applies to this dispatch only."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self._countdown: float | None = None
        self._eta: datetime.datetime | None = None

    def on_queue(self, queue: str) -> Self:
        self.job.queue = queue
        return self

    def on_connection(self, connection: str) -> Self:
        self.job.connection = connection
        return self

    def delay(self, delay: Delay) -> Self:
        """Run the job no sooner than ``delay``: seconds, a ``timedelta``, or a ``datetime``.
        The sync connection ignores it, like Laravel's sync driver."""
        self._countdown, self._eta = _resolve_delay(delay)
        return self

    def after_commit(self) -> Self:
        self.job.after_commit = True
        return self

    def before_commit(self) -> Self:
        self.job.after_commit = False
        return self

    def dispatch(self) -> bool:
        """Send the job to its connection (or the default one). Returns ``False`` if it's a
        unique job and an identical one is already queued, else ``True``.

        With ``after_commit`` (the default), the job is sent once the current transaction on
        the ``default`` database commits, and never if it rolls back. Outside a transaction it
        is sent immediately. Options, payload and connection are checked now either way, and
        the job is captured as it is now. A unique job's lock is taken when the job is sent,
        so inside a transaction ``dispatch()`` returns ``True`` and a duplicate found at
        commit is skipped (and logged).
        """
        job = self.job
        lock = unique.lock_for(job)
        token = _checked_token(job, lock)
        connection = get_connection(job.connection)
        timeout = job.timeout
        send = functools.partial(
            connection.send,
            token,
            SendOptions(
                queue=job.queue,
                countdown=self._countdown,
                eta=self._eta,
                label=class_path(type(job), kind=JOB_KIND),
                soft_time_limit=timeout,
                time_limit=None if timeout is None else hard_time_limit(timeout),
            ),
        )
        send_once = functools.partial(_send, job, lock, send)
        if not job.after_commit:
            return send_once()
        # on_commit runs the callback at once outside a transaction, so `sent` then holds the
        # result; inside one, the job is only scheduled. Not robust: a send that fails after
        # the commit raises, like Laravel, instead of only being logged while the job is lost.
        sent: list[bool] = []
        transaction.on_commit(lambda: sent.append(send_once()))
        return sent[0] if sent else True

    def dispatch_sync(self) -> None:
        """Run the job now, in this process, whatever its connection. It goes through the
        same payload round trip as on a worker, so it behaves the same when queued. A failure
        is recorded against the connection and queue the job would have been sent to. Like
        Laravel's ``dispatchSync()``, it ignores uniqueness: no lock is checked or taken."""
        job = self.job
        token = _checked_token(job)
        config = conf.get_config().queue.connection(job.connection)
        execution.run(token, origin=Origin.for_connection(config, job.queue))

    def dispatch_if(self, condition: bool) -> bool:
        """``dispatch()`` if ``condition``; ``False`` if not sent."""
        return self.dispatch() if condition else False

    def dispatch_unless(self, condition: bool) -> bool:
        """``dispatch()`` unless ``condition``; ``False`` if not sent."""
        return False if condition else self.dispatch()


def _send(job: Job, lock: UniqueLock | None, send: Callable[[], None]) -> bool:
    """Take a unique job's lock, then send it; ``False`` if an identical job holds the lock.
    A send that raises frees the lock, since no job will."""
    unique_for = job.unique_for if isinstance(job, unique.ShouldBeUnique) else 0
    if lock is not None and not unique.acquire(lock, unique_for):
        logger.info(
            "Skipped %s: an identical unique job is already queued.",
            class_path(type(job), kind=JOB_KIND),
        )
        return False
    try:
        send()
    except Exception:
        unique.release(lock)
        raise
    return True


def _checked_token(job: Job, lock: UniqueLock | None = None) -> str:
    """Check the job's options, evaluate its ``retry_until()`` deadline now, and sign it
    (with its unique lock, if any)."""
    check_options(job)
    deadline: object = job.retry_until()
    if deadline is not None:
        if not isinstance(deadline, datetime.datetime):
            raise TypeError(
                f"{type(job).__qualname__}.retry_until() must return a datetime or None, "
                f"got {type(deadline).__name__}."
            )
        deadline = _aware(deadline, f"{type(job).__qualname__}.retry_until()")
    return sign_job(job, retry_until=deadline, unique_lock=lock)


def _aware(value: datetime.datetime, label: str) -> datetime.datetime:
    if timezone.is_aware(value):
        return value
    if settings.USE_TZ:
        raise ValueError(f"{label} must be a timezone-aware datetime when USE_TZ is on.")
    # USE_TZ is off: naive datetimes mean the project's TIME_ZONE.
    return timezone.make_aware(value)


def _resolve_delay(delay: object) -> tuple[float | None, datetime.datetime | None]:
    """Return ``(countdown, eta)`` for Celery, exactly one of them set."""
    if isinstance(delay, datetime.datetime):
        return None, _aware(delay, "A delay datetime")
    return duration_seconds(
        delay, what="A delay", accepted="seconds, a timedelta or a datetime"
    ), None

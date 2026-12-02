"""``PendingDispatch``: options for one dispatch, then ``dispatch()`` sends the job.

Laravel sends a job when its ``PendingDispatch`` is destroyed, so options may follow
``dispatch()``. Python has no reliable destructor, so here ``dispatch()`` comes last.
"""

import datetime
import functools
import math
from typing import Self

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from fiction_kit.queue import execution
from fiction_kit.queue.connections import get_connection
from fiction_kit.queue.jobs import Job, check_options
from fiction_kit.queue.payload import JOB_KIND, sign_job
from fiction_kit.support.importing import class_path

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

    def dispatch(self) -> None:
        """Send the job to its connection (or the default one).

        With ``after_commit`` (the default), the job is sent once the current transaction on
        the ``default`` database commits, and never if it rolls back. Outside a transaction it
        is sent immediately. Options, payload and connection are checked now either way, and
        the job is captured as it is now.
        """
        job = self.job
        check_options(job)
        connection = get_connection(job.connection)
        send = functools.partial(
            connection.send,
            sign_job(job),
            queue=job.queue,
            countdown=self._countdown,
            eta=self._eta,
            label=class_path(type(job), kind=JOB_KIND),
        )
        if job.after_commit:
            # Not robust: a send that fails after the commit raises, like Laravel, instead of
            # only being logged while the job is lost.
            transaction.on_commit(send)
        else:
            send()

    def dispatch_sync(self) -> None:
        """Run the job now, in this process, whatever its connection. It goes through the
        same payload round trip as on a worker, so it behaves the same when queued."""
        check_options(self.job)
        execution.run(sign_job(self.job))

    def dispatch_if(self, condition: bool) -> None:
        if condition:
            self.dispatch()

    def dispatch_unless(self, condition: bool) -> None:
        if not condition:
            self.dispatch()


def _resolve_delay(delay: object) -> tuple[float | None, datetime.datetime | None]:
    """Return ``(countdown, eta)`` for Celery, exactly one of them set."""
    if isinstance(delay, datetime.datetime):
        if timezone.is_aware(delay):
            return None, delay
        if settings.USE_TZ:
            raise ValueError("A delay datetime must be timezone-aware when USE_TZ is on.")
        # USE_TZ is off: naive datetimes mean the project's TIME_ZONE.
        return None, timezone.make_aware(delay)
    if isinstance(delay, datetime.timedelta):
        seconds = delay.total_seconds()
    elif isinstance(delay, int | float) and not isinstance(delay, bool):
        seconds = delay
    else:
        raise TypeError(
            f"A delay must be seconds, a timedelta or a datetime, got {type(delay).__name__}."
        )
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("A delay must be a finite, non-negative number of seconds.")
    return seconds, None

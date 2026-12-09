"""Run a job from its signed token, and decide whether an attempt is retried.

This is what a worker does (through ``run_job``) and what the sync connection does. It knows
nothing about Celery: another attempt is requested by raising ``RetryRequested``. A job that
fails for good is recorded in ``fiction_failed_jobs`` before its ``failed()`` hook runs.

Each attempt runs the job through its middleware (``Job.middleware()``), outermost first.
``Job.release()`` ends an attempt early: it counts as an attempt but not as an exception, so
``tries`` limits attempts and ``max_exceptions`` limits exceptions, like Laravel.
"""

import datetime
import logging
from collections.abc import Callable, Sequence
from contextvars import ContextVar

from django.utils import timezone

from fiction_kit.queue import unique
from fiction_kit.queue.failed import Origin, record_failure
from fiction_kit.queue.jobs import Job, ReleaseRequested
from fiction_kit.queue.payload import JOB_KIND, UniqueLock, unsign_job
from fiction_kit.serialization import InvalidPayload
from fiction_kit.support.importing import class_path

# Laravel's `queue:work --tries` default, for jobs that don't set `tries`.
DEFAULT_TRIES = 1

logger = logging.getLogger(__name__)

# The current attempt's time limit in seconds (None: no limit), for middleware such as
# WithoutOverlapping whose locks must outlive the attempt but not a crashed worker.
_attempt_time_limit: ContextVar[int | None] = ContextVar("fiction_attempt_time_limit", default=None)


class RetryRequested(Exception):
    """Run the job again after ``countdown`` seconds. ``error`` is what the attempt raised,
    or ``None`` if the job was released. ``exceptions`` counts the attempts so far that
    raised, for ``max_exceptions``."""

    def __init__(self, countdown: float, error: Exception | None, exceptions: int) -> None:
        super().__init__(f"Retry in {countdown} s.")
        self.countdown = countdown
        self.error = error
        self.exceptions = exceptions


class JobDeadlinePassed(Exception):
    """The job's ``retry_until()`` deadline passed before it could run again."""


class MaxAttemptsExceeded(Exception):
    """The job was released after its last attempt, like Laravel's exception of that name."""


class JobReleased(Exception):
    """A job running synchronously called ``release()``: there's no queue to put it back on."""


def attempt_time_limit() -> int | None:
    """The time limit of the attempt running now, in seconds, or ``None`` for no limit."""
    return _attempt_time_limit.get()


def run(
    token: object,
    *,
    origin: Origin,
    attempt: int = 1,
    exceptions: object = 0,
    allow_retry: bool = False,
    default_tries: int = DEFAULT_TRIES,
    default_timeout: int | None = None,
) -> None:
    """Verify ``token``, rebuild its job and run it through its middleware.

    ``attempt`` counts from 1, and ``exceptions`` counts the earlier attempts that raised.
    With ``allow_retry``, a failure that has attempts (and time) left raises
    ``RetryRequested``; otherwise the failure is recorded with ``origin``, the job's
    ``failed()`` hook runs and the error is re-raised. A release raises ``RetryRequested``
    too, or fails the job if it was the last attempt; without ``allow_retry`` it raises
    ``JobReleased``. A job whose deadline has passed fails without running. A token that
    can't be verified or rebuilt is recorded as received and re-raised, running nothing.
    ``default_tries`` and ``default_timeout`` apply to jobs that don't set ``tries`` or
    ``timeout`` (``queue:work --tries`` / ``--timeout``).

    A unique job's lock is freed once the job is done: it succeeded, was skipped by its
    middleware, or failed for good (``ShouldBeUniqueUntilProcessing``: before it runs). It's
    kept while the job waits for another attempt.
    """
    try:
        exception_count = _exception_count(exceptions)
        queued = unsign_job(token)
    except Exception as exc:
        record_failure(origin, token, exc)
        raise
    job, deadline, lock = queued.job, queued.retry_until, queued.unique_lock
    if deadline is not None and timezone.now() >= deadline:
        passed = JobDeadlinePassed(f"{_label(job)} passed its retry_until() deadline.")
        _fail(job, lock, token, origin, passed)
        raise passed
    if isinstance(job, unique.ShouldBeUniqueUntilProcessing):
        unique.release(lock)
    time_limit = _attempt_time_limit.set(
        job.timeout if job.timeout is not None else default_timeout
    )
    try:
        _run_pipeline(job)
    except ReleaseRequested as release:
        if not allow_retry:
            unique.release(lock)  # nowhere to go back to: the job is done
            raise JobReleased(
                f"{_label(job)} was released, but it runs synchronously, so there's no queue "
                "to put it back on."
            ) from None
        _check_release(job, lock, token, origin, release.delay, attempt, deadline, default_tries)
        raise RetryRequested(release.delay, None, exception_count) from None
    except Exception as exc:
        exception_count += 1
        countdown = (
            _retry_countdown(job, attempt, exception_count, deadline, default_tries)
            if allow_retry
            else None
        )
        if countdown is not None:
            raise RetryRequested(countdown, exc, exception_count) from exc
        _fail(job, lock, token, origin, exc)
        raise
    else:
        unique.release(lock)
    finally:
        _attempt_time_limit.reset(time_limit)


def _exception_count(exceptions: object) -> int:
    # The count travels outside the signed token (Celery passes it between attempts), so a
    # tampered message must not be able to smuggle anything else in.
    if not isinstance(exceptions, int) or isinstance(exceptions, bool) or exceptions < 0:
        raise InvalidPayload("The message's exception count must be a non-negative int.")
    return exceptions


def _run_pipeline(job: Job) -> None:
    """Call ``job.handle()`` through ``job.middleware()``, outermost first."""
    middleware = list(job.middleware())
    for layer in middleware:
        if not callable(getattr(layer, "handle", None)):
            raise TypeError(
                f"{_label(job)}.middleware() returned {type(layer).__name__}, which has no "
                "handle(job, next_) method."
            )

    def call(index: int) -> Callable[[Job], None]:
        if index == len(middleware):
            return lambda current: current.handle()
        return lambda current: middleware[index].handle(current, call(index + 1))

    call(0)(job)


def _check_release(
    job: Job,
    lock: UniqueLock | None,
    token: object,
    origin: Origin,
    delay: float,
    attempt: int,
    deadline: datetime.datetime | None,
    default_tries: int,
) -> None:
    """Fail the job if a release would go past its last attempt or its deadline."""
    if _out_of_attempts(job, attempt, deadline, default_tries):
        error: Exception = MaxAttemptsExceeded(f"{_label(job)} has been attempted too many times.")
    elif _past_deadline(deadline, delay):
        error = JobDeadlinePassed(f"{_label(job)} passed its retry_until() deadline.")
    else:
        return
    _fail(job, lock, token, origin, error)
    # Not chained to ReleaseRequested: that's an internal signal, not part of the failure.
    raise error from None


def _retry_countdown(
    job: Job,
    attempt: int,
    exceptions: int,
    deadline: datetime.datetime | None,
    default_tries: int,
) -> float | None:
    """Seconds until the next attempt, or ``None`` if this attempt was the last."""
    if _out_of_attempts(job, attempt, deadline, default_tries):
        return None
    if job.max_exceptions is not None and exceptions >= job.max_exceptions:
        return None
    countdown = _backoff(job.backoff, attempt)
    if _past_deadline(deadline, countdown):
        return None
    return countdown


def _out_of_attempts(
    job: Job, attempt: int, deadline: datetime.datetime | None, default_tries: int
) -> bool:
    # Like Laravel, a retry_until() deadline takes precedence over tries.
    if deadline is not None:
        return False
    tries = default_tries if job.tries is None else job.tries
    return bool(tries) and attempt >= tries  # 0 means unlimited


def _past_deadline(deadline: datetime.datetime | None, countdown: float) -> bool:
    """Whether an attempt ``countdown`` seconds from now would start after the deadline."""
    return (
        deadline is not None and timezone.now() + datetime.timedelta(seconds=countdown) >= deadline
    )


def _label(job: Job) -> str:
    return class_path(type(job), kind=JOB_KIND)


def _backoff(backoff: int | Sequence[int], attempt: int) -> int:
    """The delay after failed ``attempt``: one value, or one per retry (the last repeats)."""
    if isinstance(backoff, int):
        return backoff
    return backoff[min(attempt, len(backoff)) - 1]


def _fail(job: Job, lock: UniqueLock | None, token: object, origin: Origin, exc: Exception) -> None:
    """Record the failure, free the job's unique lock, then call its ``failed()`` hook, like
    Laravel's worker."""
    record_failure(origin, token, exc)
    unique.release(lock)
    try:
        job.failed(exc)
    except Exception as hook_error:
        # Log the hook's own error, then let the job's error propagate: that's what failed.
        logger.error(
            "%s.failed() raised %s while handling %s.",
            _label(job),
            type(hook_error).__name__,
            type(exc).__name__,
            exc_info=hook_error,
        )

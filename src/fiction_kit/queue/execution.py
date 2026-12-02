"""Run a job from its signed token, and decide whether a failed attempt is retried.

This is what a worker does (through ``run_job``) and what the sync connection does. It knows
nothing about Celery: a retry is requested by raising ``RetryRequested``. A job that fails for
good is recorded in ``fiction_failed_jobs`` before its ``failed()`` hook runs.
"""

import datetime
import logging
from collections.abc import Sequence

from django.utils import timezone

from fiction_kit.queue.failed import Origin, record_failure
from fiction_kit.queue.jobs import Job
from fiction_kit.queue.payload import JOB_KIND, unsign_job
from fiction_kit.support.importing import class_path

# Laravel's `queue:work --tries` default, for jobs that don't set `tries`.
DEFAULT_TRIES = 1

logger = logging.getLogger(__name__)


class RetryRequested(Exception):
    """A failed attempt should be retried after ``countdown`` seconds. ``error`` is what
    the attempt raised."""

    def __init__(self, countdown: float, error: Exception) -> None:
        super().__init__(f"Retry in {countdown} s.")
        self.countdown = countdown
        self.error = error


class JobDeadlinePassed(Exception):
    """The job's ``retry_until()`` deadline passed before it could run again."""


def run(
    token: object,
    *,
    origin: Origin,
    attempt: int = 1,
    allow_retry: bool = False,
    default_tries: int = DEFAULT_TRIES,
) -> None:
    """Verify ``token``, rebuild its job and call ``handle()``.

    ``attempt`` counts from 1. With ``allow_retry``, a failure that has attempts (and time)
    left raises ``RetryRequested``; otherwise the failure is recorded with ``origin``, the
    job's ``failed()`` hook runs and the error is re-raised. A job whose deadline has passed
    fails without running. A token that can't be verified or rebuilt is recorded as received
    and re-raised, running nothing. ``default_tries`` applies to jobs that don't set
    ``tries`` (``queue:work --tries``).
    """
    try:
        queued = unsign_job(token)
    except Exception as exc:
        record_failure(origin, token, exc)
        raise
    job, deadline = queued.job, queued.retry_until
    if deadline is not None and timezone.now() >= deadline:
        passed = JobDeadlinePassed(
            f"{class_path(type(job), kind=JOB_KIND)} passed its retry_until() deadline."
        )
        _fail(job, token, origin, passed)
        raise passed
    try:
        job.handle()
    except Exception as exc:
        countdown = _retry_countdown(job, attempt, deadline, default_tries) if allow_retry else None
        if countdown is not None:
            raise RetryRequested(countdown, exc) from exc
        _fail(job, token, origin, exc)
        raise


def _retry_countdown(
    job: Job, attempt: int, deadline: datetime.datetime | None, default_tries: int
) -> float | None:
    """Seconds until the next attempt, or ``None`` if this attempt was the last."""
    limit = _max_attempts(job, has_deadline=deadline is not None, default_tries=default_tries)
    if limit is not None and attempt >= limit:
        return None
    countdown = _backoff(job.backoff, attempt)
    if deadline is not None and timezone.now() + datetime.timedelta(seconds=countdown) >= deadline:
        return None
    return countdown


def _max_attempts(job: Job, *, has_deadline: bool, default_tries: int) -> int | None:
    """The attempt limit, or ``None`` for unlimited."""
    limits: list[int] = []
    # Like Laravel, a retry_until() deadline takes precedence over tries.
    if not has_deadline:
        tries = default_tries if job.tries is None else job.tries
        if tries:  # 0 means unlimited
            limits.append(tries)
    if job.max_exceptions is not None:
        limits.append(job.max_exceptions)
    return min(limits, default=None)


def _backoff(backoff: int | Sequence[int], attempt: int) -> int:
    """The delay after failed ``attempt``: one value, or one per retry (the last repeats)."""
    if isinstance(backoff, int):
        return backoff
    return backoff[min(attempt, len(backoff)) - 1]


def _fail(job: Job, token: object, origin: Origin, exc: Exception) -> None:
    """Record the failure, then call the job's ``failed()`` hook, like Laravel's worker."""
    record_failure(origin, token, exc)
    try:
        job.failed(exc)
    except Exception as hook_error:
        # Log the hook's own error, then let the job's error propagate: that's what failed.
        logger.error(
            "%s.failed() raised %s while handling %s.",
            class_path(type(job), kind=JOB_KIND),
            type(hook_error).__name__,
            type(exc).__name__,
            exc_info=hook_error,
        )

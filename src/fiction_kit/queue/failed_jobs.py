"""Inspect, retry and delete rows of ``fiction_failed_jobs``: what the ``queue:failed``,
``queue:retry``, ``queue:forget``, ``queue:flush`` and ``queue:prune-failed`` commands do.

Kept apart from ``fiction_kit.queue.failed`` (which records failures) because retrying
dispatches, and dispatching runs jobs that record failures.
"""

import datetime
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from django.db import router, transaction
from django.utils import timezone

from fiction_kit import conf
from fiction_kit.queue.dispatch import PendingDispatch
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.payload import peek_job_class, unsign_job
from fiction_kit.serialization import PayloadError

# `queue:retry all`, like Laravel.
ALL = "all"


class RetryRefused(Exception):
    """The row can't be retried; the message says why, without payload values."""


@dataclass(frozen=True, slots=True)
class FailedJobSummary:
    """What ``queue:failed`` shows: never the payload, which may hold personal data."""

    id: uuid.UUID
    failed_at: datetime.datetime
    connection: str
    queue: str
    job_class: str | None
    """``None`` when the payload isn't a validly signed job."""


@dataclass(frozen=True, slots=True)
class Selection:
    rows: list[FailedJob]
    """Oldest failure first, so jobs are retried in the order they failed."""
    missing: list[str]
    """Requested IDs that match no row."""


def summaries() -> list[FailedJobSummary]:
    """Every failed job, newest first."""
    return [
        FailedJobSummary(
            id=row.pk,
            failed_at=row.failed_at,
            connection=row.connection,
            queue=row.queue,
            job_class=peek_job_class(row.payload),
        )
        for row in FailedJob.objects.order_by("-failed_at")
    ]


def find(job_id: str) -> FailedJob | None:
    """The row with ``job_id``, or ``None`` if there's none or ``job_id`` isn't a UUID."""
    try:
        pk = uuid.UUID(job_id)
    except ValueError:
        return None
    return FailedJob.objects.filter(pk=pk).first()


def select(job_ids: Sequence[str], *, queue: str | None = None) -> Selection:
    """The rows named by ``job_ids`` (or every row, if they include ``"all"``), plus every
    row on ``queue``."""
    rows: dict[uuid.UUID, FailedJob] = {}
    missing: list[str] = []
    if ALL in job_ids:
        rows.update((row.pk, row) for row in FailedJob.objects.all())
    else:
        for job_id in job_ids:
            row = find(job_id)
            if row is None:
                missing.append(job_id)
            else:
                rows[row.pk] = row
    if queue is not None:
        rows.update((row.pk, row) for row in FailedJob.objects.filter(queue=queue))
    return Selection(sorted(rows.values(), key=lambda row: row.failed_at), missing)


def retry(row: FailedJob) -> None:
    """Send the row's job back to its connection and queue, and delete the row.

    The job is rebuilt and dispatched again, so ``retry_until()`` is evaluated afresh and
    attempts start over, like Laravel. Raises ``RetryRefused`` if the payload can't be run or
    the connection no longer exists. Any error while sending (or, on a sync connection, while
    running) propagates and leaves the row as it was.
    """
    try:
        job = unsign_job(row.payload).job
    except PayloadError as error:
        raise RetryRefused(f"its payload can't be run ({error})") from None
    try:
        conf.get_config().queue.connection(row.connection)
    except ValueError as error:
        raise RetryRefused(str(error)) from None
    # One transaction: if sending fails, or a sync job fails again (recording a new row),
    # everything rolls back and only the original row remains.
    pending = PendingDispatch(job).on_connection(row.connection).on_queue(row.queue)
    with transaction.atomic(using=router.db_for_write(FailedJob)):
        # A queryset delete, so `row` keeps its pk for the caller's messages.
        FailedJob.objects.filter(pk=row.pk).delete()
        # Sent now, inside the transaction: the row is only gone once the job is on its way.
        if not pending.before_commit().dispatch():
            # Rolls back the delete: the row stays, to retry once the other job is done.
            raise RetryRefused("an identical unique job is already queued")


def forget(job_id: str) -> bool:
    """Delete one row. Returns whether it existed."""
    row = find(job_id)
    if row is None:
        return False
    FailedJob.objects.filter(pk=row.pk).delete()
    return True


def count() -> int:
    return FailedJob.objects.count()


def flush() -> int:
    """Delete every row. Returns how many were deleted."""
    deleted, _ = FailedJob.objects.all().delete()
    return deleted


def prune(older_than: datetime.timedelta) -> int:
    """Delete rows that failed more than ``older_than`` ago. Returns how many."""
    cutoff = timezone.now() - older_than
    deleted, _ = FailedJob.objects.filter(failed_at__lt=cutoff).delete()
    return deleted

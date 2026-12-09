"""Record jobs that failed for good in ``fiction_failed_jobs``, like Laravel's failed-job
provider.

Recording never hides the job's own error: if the row can't be written (e.g. migrations
haven't run), that is logged and the job's failure carries on as usual.
"""

import json
import logging
import traceback
from dataclasses import dataclass

from django.db import DatabaseError, router, transaction

from fiction_kit import conf
from fiction_kit.queue.config import ConnectionConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Origin:
    """The connection and queue a job ran from, recorded with its failure so a retry can send
    it back there."""

    connection: str
    queue: str

    @classmethod
    def for_connection(cls, config: ConnectionConfig, queue: str | None) -> "Origin":
        """The origin of a job sent to ``config`` on ``queue`` (or the connection's queue)."""
        return cls(config.name, queue or config.queue)


def record_failure(origin: Origin, message: object, exc: BaseException) -> None:
    """Store ``message`` (the job's token as received) with ``exc``'s traceback, unless the
    ``null`` driver is configured."""
    if conf.get_config().queue.failed.driver == "null":
        return
    # Imported here, not at module level: fiction_kit.queue is imported from a project's
    # celery.py before Django has loaded its apps, and defining a model then raises
    # AppRegistryNotReady.
    from fiction_kit.queue.models import FailedJob  # noqa: PLC0415

    try:
        # A savepoint: a failed insert inside the caller's transaction (a sync job) must not
        # leave that transaction unusable.
        with transaction.atomic(using=router.db_for_write(FailedJob)):
            FailedJob.objects.create(
                connection=origin.connection,
                queue=origin.queue,
                payload=_message_text(message),
                exception="".join(traceback.format_exception(exc)),
            )
    except DatabaseError as db_error:
        # Names only: the payload and the exception message may hold personal data.
        logger.error(
            "Couldn't record a failed job from %s/%s (%s) in %s.",
            origin.connection,
            origin.queue,
            type(exc).__name__,
            FailedJob._meta.db_table,
            exc_info=db_error,
        )


def _message_text(message: object) -> str:
    """The message as text. Broker messages are JSON, so anything but a string token (only a
    forged or corrupted message) is stored as its JSON form."""
    if isinstance(message, str):
        return message
    try:
        return json.dumps(message)
    except (TypeError, ValueError):
        # Only reachable from Python callers; record what it was, not its contents.
        return f"<unserializable {type(message).__name__}>"

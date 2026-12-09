"""The single Celery task every Fiction Kit job runs through.

Celery only ever sees ``fiction_kit.run_job`` with a signed JSON token, plus, on retries,
the count of earlier attempts that raised. The token is verified before anything in it is
decoded, so a message forged on the broker is rejected without importing or running anything.
"""

from celery import Task, shared_task

from fiction_kit import conf
from fiction_kit.queue import execution
from fiction_kit.queue.celery_config import (
    CONNECTION_SETTING,
    DEFAULT_TIMEOUT_SETTING,
    DEFAULT_TRIES_SETTING,
)
from fiction_kit.queue.execution import DEFAULT_TRIES, RetryRequested
from fiction_kit.queue.failed import Origin

RUN_JOB_TASK_NAME = "fiction_kit.run_job"


# acks_late + reject_on_worker_lost: a job is acknowledged only after it finishes, so a
# crashed worker's job is redelivered, like Laravel's reserved jobs. Jobs must therefore
# tolerate running twice. max_retries=None: Fiction Kit counts attempts itself (tries,
# max_exceptions, retry_until), so Celery's own limit must never cut in.
@shared_task(
    name=RUN_JOB_TASK_NAME,
    bind=True,
    max_retries=None,
    serializer="json",
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_job(self: Task[[str], None], token: str, exceptions: object = 0) -> None:
    """Rebuild the job held in ``token`` and run it, retrying as the job's options allow.
    ``exceptions`` counts earlier attempts that raised; Celery passes it from one attempt to
    the next. Returns nothing, so no payload data ever reaches the result backend."""
    try:
        execution.run(
            token,
            origin=_origin(self),
            attempt=self.request.retries + 1,
            # Unsigned, so checked (and a bad value recorded) by execution.run.
            exceptions=exceptions,
            allow_retry=True,
            # Set by `queue:work --tries` / `--timeout`; absent when the worker was started
            # another way.
            default_tries=self.app.conf.get(DEFAULT_TRIES_SETTING, DEFAULT_TRIES),
            default_timeout=self.app.conf.get(DEFAULT_TIMEOUT_SETTING) or None,
        )
    except RetryRequested as retry:
        # Celery re-sends the same message (queue, label and time limits included), with the
        # updated exception count.
        raise self.retry(
            exc=retry.error, countdown=retry.countdown, kwargs={"exceptions": retry.exceptions}
        ) from retry.error


def _origin(task: Task[[str], None]) -> Origin:
    """Where this message came from. The queue is the one it was delivered on; the connection
    is the one ``configure_celery()`` or ``queue:work`` pointed the app at. Plain lookups only,
    so working this out can never stop a job from running."""
    connection = task.app.conf.get(CONNECTION_SETTING) or conf.get_config().queue.default
    delivery_info = task.request.delivery_info or {}
    queue = delivery_info.get("routing_key") or task.app.conf.task_default_queue
    return Origin(connection=connection, queue=queue)

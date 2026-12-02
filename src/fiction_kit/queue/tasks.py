"""The single Celery task every Fiction Kit job runs through.

Celery only ever sees ``fiction_kit.run_job`` with one argument: a signed JSON token. The
token is verified before anything in it is decoded, so a message forged on the broker is
rejected without importing or running anything.
"""

import logging

from celery import shared_task

from fiction_kit.queue.jobs import Job
from fiction_kit.queue.payload import JOB_KIND, unsign_job
from fiction_kit.support.importing import class_path

RUN_JOB_TASK_NAME = "fiction_kit.run_job"

logger = logging.getLogger(__name__)


# acks_late + reject_on_worker_lost: a job is acknowledged only after it finishes, so a
# crashed worker's job is redelivered, like Laravel's reserved jobs. Jobs must therefore
# tolerate running twice.
@shared_task(
    name=RUN_JOB_TASK_NAME,
    serializer="json",
    acks_late=True,
    reject_on_worker_lost=True,
)
def run_job(token: str) -> None:
    """Rebuild the job held in ``token`` and run it. Returns nothing, so no payload data
    ever reaches the result backend."""
    job = unsign_job(token)
    try:
        job.handle()
    except Exception as exc:
        # Retries arrive in S1-06; until then every failure is final.
        _call_failed_hook(job, exc)
        raise


def _call_failed_hook(job: Job, exc: Exception) -> None:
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

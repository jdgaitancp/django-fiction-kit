"""Run a job from its signed token: what a worker (or the sync connection) does."""

import logging

from fiction_kit.queue.jobs import Job
from fiction_kit.queue.payload import JOB_KIND, unsign_job
from fiction_kit.support.importing import class_path

logger = logging.getLogger(__name__)


def run(token: object) -> None:
    """Verify ``token``, rebuild its job and call ``handle()``. On an exception, call the
    job's ``failed()`` hook, then re-raise."""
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

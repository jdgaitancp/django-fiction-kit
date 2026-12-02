"""The single Celery task every Fiction Kit job runs through.

Celery only ever sees ``fiction_kit.run_job`` with one argument: a signed JSON token. The
token is verified before anything in it is decoded, so a message forged on the broker is
rejected without importing or running anything.
"""

from celery import shared_task

from fiction_kit.queue import execution

RUN_JOB_TASK_NAME = "fiction_kit.run_job"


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
    execution.run(token)

"""The single Celery task every Fiction Kit job runs through.

Celery only ever sees ``fiction_kit.run_job`` with one argument: a signed JSON token. The
token is verified before anything in it is decoded, so a message forged on the broker is
rejected without importing or running anything.
"""

from celery import shared_task

from fiction_kit import signing

RUN_JOB_TASK_NAME = "fiction_kit.run_job"
PAYLOAD_PURPOSE = "queue"


def decode_payload(token: object) -> object:
    """Verify a queue token and decode it. Raises ``InvalidSignature`` before decoding
    anything if the token is forged, tampered with, or signed for another purpose."""
    if not isinstance(token, str):
        # Celery messages are JSON, so a broker message can carry any JSON type here.
        raise TypeError(f"A job payload must be a signed string, got {type(token).__name__}.")
    return signing.unsign(token, purpose=PAYLOAD_PURPOSE)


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
    """Run the job held in ``token``. Returns nothing, so no payload data ever reaches the
    result backend."""
    decode_payload(token)
    # S1-02 builds the Job from the decoded payload and calls its handle().

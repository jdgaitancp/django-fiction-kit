"""Turn a ``Job`` into a signed token for the broker, and back.

The payload is ``{"job": "module:Qualname", "data": <instance attributes>, "retry_until":
<deadline or None>}``, encoded by ``fiction_kit.serialization`` and signed for the ``"queue"``
purpose. The worker rebuilds the job with ``__new__`` and restores its attributes, so
``__init__`` doesn't run twice. The deadline is signed too, so it can't be extended on the
broker.
"""

import datetime
import json
from dataclasses import dataclass

from fiction_kit import signing
from fiction_kit.queue.jobs import JOB_METHOD_NAMES, Job
from fiction_kit.serialization import InvalidPayload
from fiction_kit.support.importing import ImportPathError, class_path, import_class

PAYLOAD_PURPOSE = "queue"
JOB_KEY = "job"
DATA_KEY = "data"
RETRY_UNTIL_KEY = "retry_until"
PAYLOAD_KEYS = frozenset({JOB_KEY, DATA_KEY, RETRY_UNTIL_KEY})
JOB_KIND = "Job"


@dataclass(frozen=True, slots=True)
class QueuedJob:
    """A job rebuilt from its token, with the deadline computed when it was dispatched."""

    job: Job
    retry_until: datetime.datetime | None


def sign_job(job: Job, *, retry_until: datetime.datetime | None = None) -> str:
    """Return ``job`` (and its retry deadline) as a signed token. Raises ``TypeError`` if the
    job class isn't importable or an attribute can't be serialized."""
    if not isinstance(job, Job):
        raise TypeError(f"Only Job instances can be queued, got {type(job).__name__}.")
    data = dict(vars(job))
    for name in data:
        if name in JOB_METHOD_NAMES:
            raise TypeError(
                f"{type(job).__qualname__}.{name} hides the Job method of the same name; "
                "rename the attribute."
            )
    payload = {
        JOB_KEY: class_path(type(job), kind=JOB_KIND),
        DATA_KEY: data,
        RETRY_UNTIL_KEY: retry_until,
    }
    return signing.sign(payload, purpose=PAYLOAD_PURPOSE)


def unsign_job(token: object) -> QueuedJob:
    """Verify ``token`` and rebuild its job. Raises ``InvalidSignature`` before decoding
    anything if the token is forged, tampered with, or signed for another purpose, and
    ``InvalidPayload`` if it doesn't describe a runnable job."""
    if not isinstance(token, str):
        # Celery messages are JSON, so a broker message can carry any JSON type here.
        raise TypeError(f"A job payload must be a signed string, got {type(token).__name__}.")
    payload = signing.unsign(token, purpose=PAYLOAD_PURPOSE)
    if not isinstance(payload, dict) or payload.keys() != PAYLOAD_KEYS:
        raise InvalidPayload(
            f"Job payload must have exactly the keys {', '.join(sorted(PAYLOAD_KEYS))}."
        )
    path, data, retry_until = payload[JOB_KEY], payload[DATA_KEY], payload[RETRY_UNTIL_KEY]
    if not isinstance(path, str) or not isinstance(data, dict):
        raise InvalidPayload("Job payload needs a str class path and a dict of attributes.")
    if retry_until is not None and not isinstance(retry_until, datetime.datetime):
        raise InvalidPayload("Job payload's retry_until must be a datetime or null.")
    try:
        # mypy forbids abstract classes as type[T] arguments in case they're instantiated;
        # import_class only uses Job for an issubclass() check, so the ignore is safe.
        job_class = import_class(path, Job, kind=JOB_KIND)  # type: ignore[type-abstract]
    except ImportPathError as error:
        raise InvalidPayload(str(error)) from None
    try:
        job = job_class.__new__(job_class)
    except TypeError:
        raise InvalidPayload(f"Job {path} is abstract and can't be run.") from None
    job.__dict__.update(data)
    return QueuedJob(job=job, retry_until=retry_until)


def peek_job_class(token: str) -> str | None:
    """The job class path in ``token``, for display, or ``None`` if the token isn't a validly
    signed job payload. Nothing is decoded: deleted models don't matter and nothing is
    imported."""
    try:
        raw = signing.verify(token, purpose=PAYLOAD_PURPOSE)
    except signing.InvalidSignature:
        return None
    # Signed by us, so it's JSON; the shape is still checked like any payload.
    payload = json.loads(raw)
    path = payload.get(JOB_KEY) if isinstance(payload, dict) else None
    return path if isinstance(path, str) else None

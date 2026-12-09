"""Turn a ``Job`` into a signed token for the broker, and back.

The payload is ``{"job": "module:Qualname", "data": <instance attributes>, "retry_until":
<deadline or None>, "unique_lock": <{"key", "owner"} or None>}``, encoded by
``fiction_kit.serialization`` and signed for the ``"queue"`` purpose. The worker rebuilds the
job with ``__new__`` and restores its attributes, so ``__init__`` doesn't run twice. The
deadline and the unique lock are signed too, so they can't be changed on the broker.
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
UNIQUE_LOCK_KEY = "unique_lock"
PAYLOAD_KEYS = frozenset({JOB_KEY, DATA_KEY, RETRY_UNTIL_KEY, UNIQUE_LOCK_KEY})
LOCK_FIELDS = frozenset({"key", "owner"})
JOB_KIND = "Job"


@dataclass(frozen=True, slots=True)
class UniqueLock:
    """A unique job's lock: its cache key, and the token proving which dispatch holds it."""

    key: str
    owner: str


@dataclass(frozen=True, slots=True)
class QueuedJob:
    """A job rebuilt from its token, with the deadline computed when it was dispatched and,
    for a unique job, the lock the worker frees when it's done."""

    job: Job
    retry_until: datetime.datetime | None
    unique_lock: UniqueLock | None = None


def sign_job(
    job: Job,
    *,
    retry_until: datetime.datetime | None = None,
    unique_lock: UniqueLock | None = None,
) -> str:
    """Return ``job`` (with its retry deadline and unique lock) as a signed token. Raises
    ``TypeError`` if the job class isn't importable or an attribute can't be serialized."""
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
        UNIQUE_LOCK_KEY: (
            None if unique_lock is None else {"key": unique_lock.key, "owner": unique_lock.owner}
        ),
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
    unique_lock = _unique_lock(payload[UNIQUE_LOCK_KEY])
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
    return QueuedJob(job=job, retry_until=retry_until, unique_lock=unique_lock)


def _unique_lock(value: object) -> UniqueLock | None:
    if value is None:
        return None
    if (
        not isinstance(value, dict)
        or value.keys() != LOCK_FIELDS
        or not all(isinstance(value[field], str) for field in LOCK_FIELDS)
    ):
        raise InvalidPayload("Job payload's unique_lock must be null or a str key and owner.")
    return UniqueLock(key=value["key"], owner=value["owner"])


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

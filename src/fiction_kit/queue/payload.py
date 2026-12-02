"""Turn a ``Job`` into a signed token for the broker, and back.

The payload is ``{"job": "module:Qualname", "data": <instance attributes>}``, encoded by
``fiction_kit.serialization`` and signed for the ``"queue"`` purpose. The worker rebuilds the
job with ``__new__`` and restores its attributes, so ``__init__`` doesn't run twice.
"""

from fiction_kit import signing
from fiction_kit.queue.jobs import JOB_METHOD_NAMES, Job
from fiction_kit.serialization import InvalidPayload
from fiction_kit.support.importing import ClassPathError, class_path, import_class

PAYLOAD_PURPOSE = "queue"
JOB_KEY = "job"
DATA_KEY = "data"
JOB_KIND = "Job"


def sign_job(job: Job) -> str:
    """Return ``job`` as a signed token. Raises ``TypeError`` if the job class isn't
    importable or an attribute can't be serialized."""
    if not isinstance(job, Job):
        raise TypeError(f"Only Job instances can be queued, got {type(job).__name__}.")
    data = dict(vars(job))
    for name in data:
        if name in JOB_METHOD_NAMES:
            raise TypeError(
                f"{type(job).__qualname__}.{name} hides the Job method of the same name; "
                "rename the attribute."
            )
    payload = {JOB_KEY: class_path(type(job), kind=JOB_KIND), DATA_KEY: data}
    return signing.sign(payload, purpose=PAYLOAD_PURPOSE)


def unsign_job(token: object) -> Job:
    """Verify ``token`` and rebuild its job. Raises ``InvalidSignature`` before decoding
    anything if the token is forged, tampered with, or signed for another purpose, and
    ``InvalidPayload`` if it doesn't describe a runnable job."""
    if not isinstance(token, str):
        # Celery messages are JSON, so a broker message can carry any JSON type here.
        raise TypeError(f"A job payload must be a signed string, got {type(token).__name__}.")
    payload = signing.unsign(token, purpose=PAYLOAD_PURPOSE)
    if not isinstance(payload, dict) or payload.keys() != {JOB_KEY, DATA_KEY}:
        raise InvalidPayload(f"Job payload must have exactly the keys {JOB_KEY!r}, {DATA_KEY!r}.")
    path, data = payload[JOB_KEY], payload[DATA_KEY]
    if not isinstance(path, str) or not isinstance(data, dict):
        raise InvalidPayload("Job payload needs a str class path and a dict of attributes.")
    try:
        # mypy forbids abstract classes as type[T] arguments in case they're instantiated;
        # import_class only uses Job for an issubclass() check, so the ignore is safe.
        job_class = import_class(path, Job, kind=JOB_KIND)  # type: ignore[type-abstract]
    except ClassPathError as error:
        raise InvalidPayload(str(error)) from None
    try:
        job = job_class.__new__(job_class)
    except TypeError:
        raise InvalidPayload(f"Job {path} is abstract and can't be run.") from None
    job.__dict__.update(data)
    return job

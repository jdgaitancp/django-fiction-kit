"""The ``Job`` base class: Laravel's queued job, as a Python class."""

import datetime
from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import TYPE_CHECKING, NoReturn

from fiction_kit.support.durations import duration_seconds
from fiction_kit.support.validation import check_int

if TYPE_CHECKING:
    from fiction_kit.queue.dispatch import Delay, PendingDispatch
    from fiction_kit.queue.middleware import JobMiddleware


class ReleaseRequested(Exception):
    """Raised by ``Job.release()``: end this attempt and queue the job again after
    ``delay`` seconds."""

    def __init__(self, delay: float) -> None:
        super().__init__(f"Release for {delay} s.")
        self.delay = delay


class Job(ABC):
    """A unit of work that runs on a queue worker.

    Subclass it, store what the job needs as instance attributes, and implement
    ``handle()``. Attributes travel in a signed JSON payload (see "Payloads and security"),
    and the worker rebuilds the job without calling ``__init__`` again.

    Options are class attributes, and an instance may override them. ``None`` means the
    worker's default (``queue:work --tries`` / ``--timeout``) or the configured default
    queue and connection.
    """

    tries: int | None = None
    """Total attempts, counting the first. ``0`` retries forever."""
    backoff: int | Sequence[int] = 0
    """Seconds to wait before a retry, or one value per retry (the last one repeats)."""
    timeout: int | None = None
    """Seconds a single attempt may run."""
    max_exceptions: int | None = None
    """Attempts that may end in an unhandled exception before the job fails."""
    queue: str | None = None
    connection: str | None = None
    after_commit: bool = True
    """Dispatch only once the surrounding database transaction commits."""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        # Fail at import time, not in a worker hours later.
        check_options(cls)

    @abstractmethod
    def handle(self) -> None:
        """Do the job's work."""

    def failed(self, exc: BaseException) -> None:  # noqa: B027  # optional hook, like Laravel's
        """Called once the job has failed for good, with the exception that ended it."""

    def retry_until(self) -> datetime.datetime | None:
        """The time after which the job is no longer attempted, computed at dispatch.
        ``None`` means no deadline."""
        return None

    def middleware(self) -> "Sequence[JobMiddleware]":
        """Middleware the job runs through on every attempt, outermost first. Called on the
        worker, so it isn't part of the payload."""
        return ()

    def release(self, delay: float | datetime.timedelta = 0) -> NoReturn:
        """End this attempt and put the job back on its queue after ``delay``. It counts as
        an attempt, like Laravel's ``release()``, but not as an exception."""
        raise ReleaseRequested(duration_seconds(delay, what="A release delay"))

    # Dispatching: set options, then call dispatch(), e.g.
    # ProcessPodcast(podcast).on_queue("audio").delay(60).dispatch()

    def on_queue(self, queue: str) -> "PendingDispatch":
        return self._pending().on_queue(queue)

    def on_connection(self, connection: str) -> "PendingDispatch":
        return self._pending().on_connection(connection)

    def delay(self, delay: "Delay") -> "PendingDispatch":
        return self._pending().delay(delay)

    def before_commit(self) -> "PendingDispatch":
        # No after_commit() here: that name is the option. PendingDispatch has both.
        return self._pending().before_commit()

    def dispatch(self) -> bool:
        return self._pending().dispatch()

    def dispatch_sync(self) -> None:
        self._pending().dispatch_sync()

    def dispatch_if(self, condition: bool) -> bool:
        return self._pending().dispatch_if(condition)

    def dispatch_unless(self, condition: bool) -> bool:
        return self._pending().dispatch_unless(condition)

    def _pending(self) -> "PendingDispatch":
        # dispatch imports this module (through payload and connections), so import lazily.
        from fiction_kit.queue.dispatch import PendingDispatch

        return PendingDispatch(self)


# Methods an instance attribute must not hide, e.g. `self.delay = 5` would break .delay().
JOB_METHOD_NAMES = frozenset(
    name for name, value in vars(Job).items() if callable(value) and not name.startswith("__")
)


def check_options(source: Job | type[Job]) -> None:
    """Check a job class's (or instance's) options, raising ``TypeError`` or ``ValueError``
    with the class and attribute name."""
    owner = source if isinstance(source, type) else type(source)

    def label(name: str) -> str:
        return f"{owner.__qualname__}.{name}"

    _check_count(label("tries"), source.tries, minimum=0)
    _check_count(label("timeout"), source.timeout, minimum=1)
    _check_count(label("max_exceptions"), source.max_exceptions, minimum=1)
    _check_backoff(label("backoff"), source.backoff)
    _check_name(label("queue"), source.queue)
    _check_name(label("connection"), source.connection)
    if not isinstance(source.after_commit, bool):
        raise TypeError(f"{label('after_commit')} must be True or False.")
    # ShouldBeUnique's option; read generically, since that mixin builds on this module.
    unique_for = getattr(source, "unique_for", None)
    if unique_for is not None:
        check_int(label("unique_for"), unique_for, minimum=0)


def _check_count(label: str, value: object, *, minimum: int) -> None:
    if value is None:
        return
    check_int(label, value, minimum=minimum)


def _check_backoff(label: str, value: object) -> None:
    if isinstance(value, list | tuple):
        if not value:
            raise ValueError(f"{label} must not be empty.")
        for delay in value:
            check_int(label, delay, minimum=0)
    else:
        check_int(label, value, minimum=0)


def _check_name(label: str, value: object) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a str, got {type(value).__name__}.")
    if not value:
        raise ValueError(f"{label} must not be empty.")

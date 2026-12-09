"""Jobs used only by the test suite. They live at module level so payloads can import them."""

import datetime
import time
from collections.abc import Callable, Sequence
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded

from fiction_kit.queue import Job, ShouldBeUnique, ShouldBeUniqueUntilProcessing
from fiction_kit.queue.middleware import JobMiddleware, RateLimited, WithoutOverlapping
from fiction_kit.queue.models import FailedJob
from tests.testapp.models import Author

# What the jobs below did, so tests can assert on it. Tests clear these lists first.
handled: list[tuple[str, object]] = []
failures: list[tuple[str, BaseException]] = []


class JobFailedError(Exception):
    """Raised by FailingJob.handle()."""


class SendWelcome(Job):
    def __init__(self, author: Author, greeting: str = "Hello") -> None:
        self.author = author
        self.greeting = greeting
        handled.append(("init", greeting))

    def handle(self) -> None:
        handled.append(("handle", (self.author, self.greeting)))


class FailingJob(Job):
    def handle(self) -> None:
        raise JobFailedError("handle broke")

    def failed(self, exc: BaseException) -> None:
        failures.append(("failed", exc))


class BrokenFailedHook(Job):
    def handle(self) -> None:
        raise JobFailedError("handle broke")

    def failed(self, exc: BaseException) -> None:
        raise RuntimeError("failed hook broke too")


class NotAJob:
    """Importable but not a Job: payloads naming it must be rejected."""


class RecordJob(Job):
    """Records a value when handled; no database, so a worker thread can run it."""

    def __init__(self, value: str) -> None:
        self.value = value

    def handle(self) -> None:
        handled.append(("record", self.value))


class ReportJob(RecordJob):
    """Sets its queue on the class, like most real jobs."""

    queue = "reports"


class DeadlineJob(RecordJob):
    """Stops retrying at a deadline it was given."""

    def __init__(self, value: str, deadline: datetime.datetime) -> None:
        super().__init__(value)
        self.deadline = deadline

    def retry_until(self) -> datetime.datetime | None:
        return self.deadline


ATTEMPT = "attempt"


class FlakyJob(Job):
    """Fails its first ``failures`` attempts, then succeeds. Records each attempt's time."""

    tries: int | None = 3
    backoff = [1, 2]

    def __init__(self, failures: int) -> None:
        self.failures = failures

    def handle(self) -> None:
        handled.append((ATTEMPT, time.monotonic()))
        if attempts() <= self.failures:
            raise JobFailedError("not yet")

    def failed(self, exc: BaseException) -> None:
        failures.append(("failed", exc))


def attempts() -> int:
    return sum(1 for name, _ in handled if name == ATTEMPT)


class TimesOutJob(Job):
    """Raises what Celery raises inside a task when its soft time limit passes."""

    tries = 2

    def handle(self) -> None:
        raise SoftTimeLimitExceeded


class WriteFileJob(Job):
    """Appends a line to a file: a side effect another process can see."""

    def __init__(self, path: str, line: str) -> None:
        self.path = path
        self.line = line

    def handle(self) -> None:
        with open(self.path, "a", encoding="utf-8") as file:
            file.write(f"{self.line}\n")


class CountsFailedRows(Job):
    """Fails, and records in failed() how many failed-job rows exist by then."""

    def handle(self) -> None:
        raise JobFailedError("handle broke")

    def failed(self, exc: BaseException) -> None:
        handled.append(("failed_rows", FailedJob.objects.count()))


class Layer:
    """Middleware that records when it runs, around the rest of the pipeline."""

    def __init__(self, name: str) -> None:
        self.name = name

    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        handled.append(("before", self.name))
        next_(job)
        handled.append(("after", self.name))


class Gate:
    """Middleware that stops the job without running it."""

    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        handled.append(("gate", "closed"))


class BrokenLayer:
    def handle(self, job: Job, next_: Callable[[Job], None]) -> None:
        raise JobFailedError("middleware broke")


MIDDLEWARE: dict[str, Callable[[], JobMiddleware]] = {
    "a": lambda: Layer("a"),
    "b": lambda: Layer("b"),
    "gate": Gate,
    "broken": BrokenLayer,
}


class LayeredJob(Job):
    """Runs through the named middleware from MIDDLEWARE, then records its value."""

    def __init__(self, value: str, layers: list[str]) -> None:
        self.value = value
        self.layers = layers

    def middleware(self) -> Sequence[JobMiddleware]:
        return [MIDDLEWARE[name]() for name in self.layers]

    def handle(self) -> None:
        handled.append(("handle", self.value))

    def failed(self, exc: BaseException) -> None:
        failures.append(("failed", exc))


class NotMiddlewareJob(Job):
    """Returns something that isn't middleware: the worker must reject it."""

    # Any, because the point is to break the declared type at runtime.
    def middleware(self) -> Sequence[Any]:
        return [object()]

    def handle(self) -> None:
        handled.append(("handle", "ran anyway"))


class ReleasingJob(Job):
    """Releases itself on every attempt, recording each one."""

    def __init__(self, delay: int) -> None:
        self.delay_seconds = delay

    def handle(self) -> None:
        handled.append((ATTEMPT, time.monotonic()))
        self.release(self.delay_seconds)

    def failed(self, exc: BaseException) -> None:
        failures.append(("failed", exc))


class AlternatingJob(Job):
    """Odd attempts release, even attempts raise: only the raises are exceptions."""

    tries = 0
    max_exceptions = 2

    def handle(self) -> None:
        handled.append((ATTEMPT, time.monotonic()))
        if attempts() % 2:
            self.release(0)
        raise JobFailedError("even attempt")

    def failed(self, exc: BaseException) -> None:
        failures.append(("failed", exc))


class OverlapJob(Job):
    """Records its value inside a WithoutOverlapping lock built from its options."""

    timeout: int | None = 30

    def __init__(
        self,
        value: str,
        key: str = "",
        *,
        release_after: int | None = None,
        expire_after: int | None = None,
        dont_release: bool = False,
        shared: bool = False,
    ) -> None:
        self.value = value
        self.key = key
        self.release_after_seconds = release_after
        self.expire_after_seconds = expire_after
        self.dont_release = dont_release
        self.shared = shared

    def middleware(self) -> Sequence[JobMiddleware]:
        lock = WithoutOverlapping(self.key)
        if self.release_after_seconds is not None:
            lock = lock.release_after(self.release_after_seconds)
        if self.expire_after_seconds is not None:
            lock = lock.expire_after(self.expire_after_seconds)
        if self.dont_release:
            lock = lock.dont_release()
        if self.shared:
            lock = lock.shared()
        return [lock]

    def handle(self) -> None:
        handled.append(("overlap", self.value))


class OtherOverlapJob(OverlapJob):
    """Same lock key as OverlapJob, different class."""


class LimitedJob(Job):
    """Rate limited by the named limiter."""

    def __init__(self, value: str, limiter: str = "tests", dont_release: bool = False) -> None:
        self.value = value
        self.limiter = limiter
        self.dont_release = dont_release

    def middleware(self) -> Sequence[JobMiddleware]:
        limited = RateLimited(self.limiter)
        return [limited.dont_release() if self.dont_release else limited]

    def handle(self) -> None:
        handled.append(("limited", self.value))


class UniqueJob(ShouldBeUnique, Job):
    """Unique per report id until it has been processed."""

    def __init__(self, report_id: int, *, fail: bool = False, release: bool = False) -> None:
        self.report_id = report_id
        self.fail = fail
        self.release_it = release

    def unique_id(self) -> str | int:
        return self.report_id

    def handle(self) -> None:
        handled.append(("unique", self.report_id))
        if self.release_it:
            self.release(0)
        if self.fail:
            raise JobFailedError("unique job broke")


class OtherUniqueJob(UniqueJob):
    """Same unique id as UniqueJob, different class."""


class TimedUniqueJob(UniqueJob):
    unique_for = 3600


class ProcessingUniqueJob(ShouldBeUniqueUntilProcessing, Job):
    """Unique until it starts: handle() can dispatch its own successor."""

    def __init__(self, report_id: int) -> None:
        self.report_id = report_id

    def unique_id(self) -> str | int:
        return self.report_id

    def handle(self) -> None:
        successor = ProcessingUniqueJob(self.report_id)
        handled.append(("successor sent", successor.before_commit().dispatch()))


class BadUniqueIdJob(ShouldBeUnique, Job):
    def unique_id(self) -> str | int:
        return 1.5  # type: ignore[return-value]  # invalid on purpose

    def handle(self) -> None:
        handled.append(("handle", "never"))

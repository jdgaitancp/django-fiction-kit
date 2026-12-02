"""Jobs used only by the test suite. They live at module level so payloads can import them."""

import datetime
import time

from celery.exceptions import SoftTimeLimitExceeded

from fiction_kit.queue import Job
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

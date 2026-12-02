"""Jobs used only by the test suite. They live at module level so payloads can import them."""

from fiction_kit.queue import Job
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

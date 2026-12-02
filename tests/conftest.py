"""Fixtures shared across the test suite."""

import datetime
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from celery import Celery

from tests.testapp import jobs

RECORDING_BROKER_URL = "redis://localhost:6379/0"


@dataclass(frozen=True)
class SentTask:
    """What a Celery app would have published to the broker."""

    name: str
    args: tuple[object, ...]
    queue: str | None
    url: str | None = None
    """The broker URL of a dedicated connection; ``None`` means the app's own pool."""
    transport_options: dict[str, object] | None = None
    countdown: float | None = None
    eta: datetime.datetime | None = None
    shadow: str | None = None
    soft_time_limit: float | None = None
    time_limit: float | None = None


class RecordingApp(Celery):
    """A Celery app whose broker publish (the external boundary) is recorded instead."""

    def __init__(self) -> None:
        super().__init__("fiction-kit-recording", set_as_current=False)
        self.conf.update(broker_url=RECORDING_BROKER_URL)
        self.sent: list[SentTask] = []

    def send_task(
        self, name: str, *args: Any, **kwargs: Any
    ) -> Any:  # records instead of publishing
        connection = kwargs.get("connection")
        self.sent.append(
            SentTask(
                name=name,
                args=kwargs["args"],
                queue=kwargs.get("queue"),
                url=connection.as_uri(include_password=True) if connection else None,
                transport_options=connection.transport_options if connection else None,
                countdown=kwargs.get("countdown"),
                eta=kwargs.get("eta"),
                shadow=kwargs.get("shadow"),
                soft_time_limit=kwargs.get("soft_time_limit"),
                time_limit=kwargs.get("time_limit"),
            )
        )


@pytest.fixture
def recording_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[RecordingApp]:
    """A recording Celery app that connections use as the project's app, so ``dispatch()``
    publishes to it. Celery's own global current app is left alone."""
    app = RecordingApp()
    monkeypatch.setattr("fiction_kit.queue.connections.current_app", app)
    yield app
    app.close()


@pytest.fixture
def job_log() -> Iterator[None]:
    """Clear what the test jobs in ``tests.testapp.jobs`` recorded, before and after."""
    jobs.handled.clear()
    jobs.failures.clear()
    yield
    jobs.handled.clear()
    jobs.failures.clear()

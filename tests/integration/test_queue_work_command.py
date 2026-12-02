"""``manage.py fiction queue:work`` in a real subprocess, processing a job from Redis."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from celery import Celery
from django.test import override_settings
from kombu import Queue

from fiction_kit.queue import configure_celery
from tests.testapp.jobs import WriteFileJob

REDIS_URL = os.environ.get("REDIS_URL", "")
STARTUP_AND_RUN_SECONDS = 30.0
SHUTDOWN_SECONDS = 15.0
POLL_SECONDS = 0.1

pytestmark = [
    pytest.mark.skipif(
        not REDIS_URL, reason="REDIS_URL is not set; Redis integration tests need a Redis server"
    ),
    # Dispatching outside a transaction, so after_commit sends at once.
    pytest.mark.django_db(transaction=True),
]


@pytest.fixture
def worker_fiction() -> Mapping[str, object]:
    # Imported here: the module reads REDIS_URL, which only exists when this test runs.
    from tests import worker_settings

    return worker_settings.FICTION


@pytest.fixture
def sender(worker_fiction: dict[str, object], monkeypatch: pytest.MonkeyPatch) -> Iterator[Celery]:
    """The dispatching side: an app configured from the same FICTION as the worker."""
    with override_settings(FICTION=worker_fiction):
        app = Celery("fiction-kit-sender", set_as_current=False)
        configure_celery(app)
        monkeypatch.setattr("fiction_kit.queue.connections.current_app", app)
        with app.connection_for_write() as connection:
            Queue(app.conf.task_default_queue, channel=connection.default_channel).purge()
        yield app
        app.close()


@pytest.fixture
def worker_log(tmp_path: Path) -> Path:
    return tmp_path / "worker.log"


@pytest.fixture
def worker(worker_log: Path) -> Iterator[subprocess.Popen[bytes]]:
    with worker_log.open("wb") as log:
        process = subprocess.Popen(  # noqa: S603  # fixed argv, no shell, no user input
            [
                sys.executable,
                "-m",
                "django",
                "fiction",
                "queue:work",
                "--concurrency=1",
                "--timeout=30",
            ],
            env={**os.environ, "DJANGO_SETTINGS_MODULE": "tests.worker_settings"},
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            yield process
        finally:
            # SIGTERM is Celery's warm shutdown: finish the current job, then exit.
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=SHUTDOWN_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def test_queue_work_processes_a_dispatched_job(
    sender: Celery, worker: subprocess.Popen[bytes], worker_log: Path, tmp_path: Path
) -> None:
    output = tmp_path / "job-output.txt"

    WriteFileJob(str(output), "processed by queue:work").dispatch()

    deadline = time.monotonic() + STARTUP_AND_RUN_SECONDS
    while not output.exists() and time.monotonic() < deadline:
        assert worker.poll() is None, worker_log.read_text(errors="replace")
        time.sleep(POLL_SECONDS)
    assert output.exists(), worker_log.read_text(errors="replace")
    assert output.read_text() == "processed by queue:work\n"
    log = worker_log.read_text(errors="replace")
    assert "Processing jobs from the 'redis' connection on queues: fiction-kit-worker-test" in log

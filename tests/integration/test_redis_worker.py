"""A real Celery worker consuming from a real Redis. Needs REDIS_URL (CI sets it)."""

import os
import time
from collections.abc import Iterator

import pytest
from celery import Celery
from celery.contrib.testing.worker import start_worker
from django.test import override_settings
from kombu import Queue

from fiction_kit.queue import configure_celery
from fiction_kit.queue.connections import get_connection
from fiction_kit.queue.payload import sign_job
from tests.testapp import jobs
from tests.testapp.jobs import RecordJob

REDIS_URL = os.environ.get("REDIS_URL", "")
WAIT_SECONDS = 10.0
POLL_SECONDS = 0.05
QUEUE_NAME = "fiction-kit-test"

pytestmark = pytest.mark.skipif(
    not REDIS_URL, reason="REDIS_URL is not set; Redis integration tests need a Redis server"
)


@pytest.fixture
def worker_app() -> Iterator[Celery]:
    fiction = {
        "queue": {
            "default": "redis",
            "connections": {"redis": {"driver": "redis", "url": REDIS_URL, "queue": QUEUE_NAME}},
        }
    }
    with override_settings(FICTION=fiction):
        app = Celery("fiction-kit-integration", set_as_current=False)
        configure_celery(app)
        # Drop messages an interrupted earlier run left behind, so they're never consumed.
        with app.connection_for_write() as connection:
            Queue(QUEUE_NAME, channel=connection.default_channel).purge()
        with start_worker(app, perform_ping_check=False, queues=[QUEUE_NAME]):
            yield app
        app.close()


@pytest.fixture(autouse=True)
def clear_job_log() -> Iterator[None]:
    jobs.handled.clear()
    yield
    jobs.handled.clear()


def wait_for_handled(expected: list[tuple[str, object]]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while jobs.handled != expected and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    assert jobs.handled == expected


def test_a_job_sent_through_redis_is_run_by_a_real_worker(worker_app: Celery) -> None:
    get_connection(app=worker_app).send(sign_job(RecordJob("from redis")))

    wait_for_handled([("record", "from redis")])

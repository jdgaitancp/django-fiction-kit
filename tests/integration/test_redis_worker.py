"""A real Celery worker consuming from a real Redis. Needs REDIS_URL (CI sets it)."""

import itertools
import math
import os
import time
from collections.abc import Callable, Iterator

import pytest
from celery import Celery
from celery.contrib.testing.worker import start_worker
from django.core.cache import cache
from django.test import override_settings
from kombu import Queue

from fiction_kit import rate_limiting
from fiction_kit.queue import configure_celery, failed_jobs
from fiction_kit.queue.connections import get_connection
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.payload import sign_job
from fiction_kit.rate_limiting import Limit, RateLimiter
from tests.testapp import jobs
from tests.testapp.jobs import (
    ATTEMPT,
    FailingJob,
    FlakyJob,
    LimitedJob,
    RecordJob,
    UniqueJob,
    attempts,
)

REDIS_URL = os.environ.get("REDIS_URL", "")
WAIT_SECONDS = 15.0
POLL_SECONDS = 0.05
QUEUE_NAME = "fiction-kit-test"
DELAY_SECONDS = 1

pytestmark = [
    pytest.mark.usefixtures("job_log"),
    # Dispatching outside a transaction, so after_commit sends at once.
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        not REDIS_URL, reason="REDIS_URL is not set; Redis integration tests need a Redis server"
    ),
]


@pytest.fixture
def worker_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[Celery]:
    fiction = {
        "queue": {
            "default": "redis",
            "connections": {"redis": {"driver": "redis", "url": REDIS_URL, "queue": QUEUE_NAME}},
        }
    }
    with override_settings(FICTION=fiction):
        app = Celery("fiction-kit-integration", set_as_current=False)
        configure_celery(app)
        # dispatch() publishes through the project's app; this one is it.
        monkeypatch.setattr("fiction_kit.queue.connections.current_app", app)
        # Drop messages an interrupted earlier run left behind, so they're never consumed.
        with app.connection_for_write() as connection:
            Queue(QUEUE_NAME, channel=connection.default_channel).purge()
        with start_worker(app, perform_ping_check=False, queues=[QUEUE_NAME]):
            yield app
        app.close()


def wait_for_handled(expected: list[tuple[str, object]]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while jobs.handled != expected and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    assert jobs.handled == expected


def test_a_job_sent_through_redis_is_run_by_a_real_worker(worker_app: Celery) -> None:
    get_connection(app=worker_app).send(sign_job(RecordJob("from redis")))

    wait_for_handled([("record", "from redis")])


def test_a_dispatched_job_is_run_by_a_real_worker(worker_app: Celery) -> None:
    RecordJob("dispatched").dispatch()

    wait_for_handled([("record", "dispatched")])


def test_a_delayed_job_waits_before_running(worker_app: Celery) -> None:
    started = time.monotonic()

    RecordJob("later").delay(DELAY_SECONDS).dispatch()

    wait_for_handled([("record", "later")])
    assert time.monotonic() - started >= DELAY_SECONDS


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_SECONDS
    while not condition() and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    assert condition()


def test_retries_follow_the_configured_backoff(worker_app: Celery) -> None:
    FlakyJob(failures=2).dispatch()

    wait_until(lambda: attempts() == 3)
    times = [
        moment for name, moment in jobs.handled if name == ATTEMPT and isinstance(moment, float)
    ]
    gaps = [later - earlier for earlier, later in itertools.pairwise(times)]
    # backoff = [1, 2]: at least 1 s before the second attempt, 2 s before the third.
    assert gaps[0] >= 1
    assert gaps[1] >= 2
    assert jobs.failures == []


def test_a_job_out_of_tries_calls_failed(worker_app: Celery) -> None:
    FlakyJob(failures=99).dispatch()

    wait_until(lambda: len(jobs.failures) == 1)
    assert attempts() == FlakyJob.tries


def test_a_job_that_fails_for_good_is_recorded_with_its_queue(worker_app: Celery) -> None:
    token = sign_job(FailingJob())

    get_connection(app=worker_app).send(token)

    # failed() runs after the row is written, so the row exists once it has run.
    wait_until(lambda: len(jobs.failures) == 1)
    row = FailedJob.objects.get()
    assert (row.connection, row.queue, row.payload) == ("redis", QUEUE_NAME, token)
    assert "JobFailedError: handle broke" in row.exception


def test_a_retried_failed_job_is_run_again_by_the_worker(worker_app: Celery) -> None:
    row = FailedJob.objects.create(
        connection="redis",
        queue=QUEUE_NAME,
        payload=sign_job(RecordJob("retried")),
        exception="JobFailedError",
    )

    failed_jobs.retry(row)

    wait_for_handled([("record", "retried")])
    assert not FailedJob.objects.exists()


@pytest.fixture
def redis_cache(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Django's cache on Redis, shared by the test and the worker, and a fresh limiter."""
    backend = {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL}
    monkeypatch.setattr(rate_limiting, "rate_limiter", RateLimiter(clock=_near_a_minute_boundary()))
    with override_settings(CACHES={"default": backend}):
        cache.clear()
        yield
        cache.clear()


def _near_a_minute_boundary() -> Callable[[], float]:
    """A real-time clock shifted to 1.5 s before a minute boundary, so two jobs run back to
    back fall in the same one-minute window, and the next window opens 1.5 s later."""
    now = time.time()
    offset = (math.floor(now / 60) + 1) * 60 - 1.5 - now
    return lambda: time.time() + offset


@pytest.mark.usefixtures("redis_cache")
def test_a_rate_limited_job_is_released_then_run_by_a_real_worker(worker_app: Celery) -> None:
    rate_limiting.rate_limiter.define("tests", lambda job: Limit.per_minute(1).by("redis"))
    first, second = LimitedJob("first"), LimitedJob("second")
    second.tries = 0  # a release counts as an attempt; keep trying until the window resets

    first.dispatch()
    wait_for_handled([("limited", "first")])
    started = time.monotonic()
    second.dispatch()  # same window, so over the limit

    # Released until the window resets (1.5 s), plus Laravel's 3 s padding.
    wait_for_handled([("limited", "first"), ("limited", "second")])
    assert time.monotonic() - started >= rate_limiting.RELEASE_PADDING


@pytest.mark.usefixtures("redis_cache")
def test_a_unique_job_runs_once_and_frees_its_lock_on_a_real_worker(worker_app: Celery) -> None:
    worker_app.control.cancel_consumer(QUEUE_NAME, reply=True)  # hold jobs on the broker

    assert UniqueJob(7).dispatch() is True
    assert UniqueJob(7).dispatch() is False
    worker_app.control.add_consumer(QUEUE_NAME, reply=True)

    wait_for_handled([("unique", 7)])
    # The worker frees the lock right after the job finishes; dispatch() takes it, so poll
    # with it once per try rather than through wait_until(), which re-checks its condition.
    deadline = time.monotonic() + WAIT_SECONDS
    while not UniqueJob(7).dispatch():
        assert time.monotonic() < deadline, "the worker never freed the unique lock"
        time.sleep(POLL_SECONDS)
    wait_for_handled([("unique", 7), ("unique", 7)])

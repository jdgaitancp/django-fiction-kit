from collections.abc import Iterator
from io import StringIO
from typing import Any

import pytest
from celery import Celery
from django.core.management import call_command
from django.core.management.base import CommandError, OutputWrapper
from django.core.management.color import no_style
from django.test import override_settings

from fiction_kit.fiction_commands import QueueWorkCommand
from fiction_kit.queue.celery_config import (
    DEFAULT_TIMEOUT_SETTING,
    DEFAULT_TRIES_SETTING,
    JSON_ONLY,
)
from tests import celery_app

REDIS_URL = "redis://localhost:6379/7"
OTHER_URL = "redis://other-host:6379/1"
AMQP_URL = "amqp://guest:guest@localhost:5672//"
QUEUE = {
    "default": "redis",
    "celery_app": "tests.celery_app:app",
    "connections": {
        "redis": {"driver": "redis", "url": REDIS_URL, "queue": "default", "retry_after": 900},
        "other": {"driver": "redis", "url": OTHER_URL, "queue": "reports"},
        "rabbitmq": {"driver": "rabbitmq", "url": AMQP_URL, "queue": "jobs"},
        "inline": {"driver": "sync"},
    },
}
worker_settings = override_settings(FICTION={"queue": QUEUE})


class WorkerCalls:
    """What ``Celery.worker_main`` (the blocking external boundary) was asked to do."""

    def __init__(self) -> None:
        self.argv: list[str] | None = None
        self.conf: dict[str, Any] = {}


@pytest.fixture
def worker(monkeypatch: pytest.MonkeyPatch) -> Iterator[WorkerCalls]:
    calls = WorkerCalls()

    def worker_main(app: Celery, argv: list[str] | None = None) -> None:
        calls.argv = argv
        calls.conf = {
            key: app.conf.get(key)
            for key in (
                "broker_url",
                "task_default_queue",
                "broker_transport_options",
                DEFAULT_TRIES_SETTING,
                DEFAULT_TIMEOUT_SETTING,
                *JSON_ONLY,
            )
        }

    monkeypatch.setattr(Celery, "worker_main", worker_main)
    # Each test starts from the app as celery.py left it.
    original = dict(celery_app.app.conf)
    yield calls
    celery_app.app.conf.clear()
    celery_app.app.conf.update(original)


def work(*args: str) -> str:
    stdout = StringIO()
    call_command("fiction", "queue:work", *args, stdout=stdout, no_color=True)
    return stdout.getvalue()


@worker_settings
def test_defaults_match_laravels_queue_work(worker: WorkerCalls) -> None:
    work()

    assert worker.argv == [
        "worker",
        "--loglevel=INFO",
        "--queues=default",
        "--soft-time-limit=60",
        "--time-limit=65",
    ]
    assert worker.conf["broker_url"] == REDIS_URL
    assert worker.conf["broker_transport_options"] == {"visibility_timeout": 900}
    assert worker.conf[DEFAULT_TRIES_SETTING] == 1
    # Read by run_job, so middleware locks expire with the worker's time limit.
    assert worker.conf[DEFAULT_TIMEOUT_SETTING] == 60


@worker_settings
def test_every_flag_is_translated(worker: WorkerCalls) -> None:
    work(
        "--queue=high,default",
        "--concurrency=4",
        "--timeout=120",
        "--tries=3",
        "--max-jobs=1000",
    )

    assert worker.argv == [
        "worker",
        "--loglevel=INFO",
        "--queues=high,default",
        "--concurrency=4",
        "--soft-time-limit=120",
        "--time-limit=125",
        "--max-tasks-per-child=1000",
    ]
    assert worker.conf[DEFAULT_TRIES_SETTING] == 3


@worker_settings
def test_timeout_zero_disables_the_workers_time_limits(worker: WorkerCalls) -> None:
    work("--timeout=0")

    assert worker.argv is not None
    assert not any("time-limit" in arg for arg in worker.argv)
    assert worker.conf[DEFAULT_TIMEOUT_SETTING] == 0


@worker_settings
def test_tries_zero_means_retry_forever(worker: WorkerCalls) -> None:
    work("--tries=0")

    assert worker.conf[DEFAULT_TRIES_SETTING] == 0


@worker_settings
@pytest.mark.parametrize(
    ("connection", "url", "queue"),
    [("other", OTHER_URL, "reports"), ("rabbitmq", AMQP_URL, "jobs")],
)
def test_a_named_connection_points_the_worker_at_its_broker(
    worker: WorkerCalls, connection: str, url: str, queue: str
) -> None:
    work(connection)

    assert worker.conf["broker_url"] == url
    assert worker.argv is not None
    assert f"--queues={queue}" in worker.argv


@worker_settings
def test_the_worker_only_accepts_json(worker: WorkerCalls) -> None:
    celery_app.app.conf.update(accept_content=["json", "pickle"])

    work()

    assert worker.conf["accept_content"] == ["json"]


@worker_settings
def test_the_worker_says_what_it_listens_to(worker: WorkerCalls) -> None:
    output = work("--queue=high,default")

    assert "Processing jobs from the 'redis' connection on queues: high, default" in output
    assert REDIS_URL not in output  # broker URLs may hold passwords


@worker_settings
def test_a_sync_connection_needs_no_worker(worker: WorkerCalls) -> None:
    with pytest.raises(CommandError, match="'inline' uses the sync driver"):
        work("inline")

    assert worker.argv is None


@worker_settings
def test_an_unknown_connection_is_rejected(worker: WorkerCalls) -> None:
    with pytest.raises(CommandError, match="Unknown queue connection 'redsi'"):
        work("redsi")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--concurrency=0"], "--concurrency"),
        (["--concurrency=x"], "--concurrency"),
        (["--timeout=-1"], "--timeout"),
        (["--tries=-1"], "--tries"),
        (["--max-jobs=0"], "--max-jobs"),
        (["--queue="], "--queue"),
        (["--queue=high,,low"], "--queue"),
    ],
)
@worker_settings
def test_invalid_flags_are_rejected(worker: WorkerCalls, args: list[str], message: str) -> None:
    with pytest.raises(CommandError, match=message):
        work(*args)

    assert worker.argv is None


@override_settings(FICTION={"queue": {**QUEUE, "celery_app": None}})
def test_without_a_celery_app_setting_the_error_says_how_to_add_it(worker: WorkerCalls) -> None:
    with pytest.raises(CommandError, match=r"Set FICTION\['queue'\]\['celery_app'\]"):
        work()


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("tests.no_such_module:app", "can't be imported"),
        ("tests.celery_app:not_an_app", "isn't a Celery app"),
    ],
)
def test_a_bad_celery_app_is_reported(worker: WorkerCalls, path: str, message: str) -> None:
    with (
        override_settings(FICTION={"queue": {**QUEUE, "celery_app": path}}),
        pytest.raises(CommandError, match=message),
    ):
        work()


def test_queue_work_is_listed() -> None:
    stdout = StringIO()
    call_command("fiction", "list", stdout=stdout, no_color=True)

    assert "queue:work" in stdout.getvalue()


def test_handle_rejects_options_of_the_wrong_type() -> None:
    # argparse converts the values; a direct caller passing strings gets a clear error.
    command = QueueWorkCommand(
        stdout=OutputWrapper(StringIO()), stderr=OutputWrapper(StringIO()), style=no_style()
    )

    with pytest.raises(TypeError, match="Expected int, got str"):
        command.handle(
            connection=None, queue=(), concurrency=None, timeout="60", tries=1, max_jobs=None
        )

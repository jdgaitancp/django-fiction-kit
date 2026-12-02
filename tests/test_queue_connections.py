from collections.abc import Iterator
from typing import Any

import pytest
from celery import Celery
from django.test import override_settings

from fiction_kit.queue.config import ConnectionConfig
from fiction_kit.queue.connections import BrokerConnection, SyncConnection, get_connection
from fiction_kit.queue.payload import sign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME
from tests.testapp import jobs
from tests.testapp.jobs import FailingJob, JobFailedError, RecordJob

DEFAULT_URL = "redis://localhost:6379/0"
OTHER_URL = "redis://other-host:6379/1"
AMQP_URL = "amqp://guest:guest@localhost:5672//"
QUEUE_CONFIG = {
    "default": "redis",
    "connections": {
        "redis": {"driver": "redis", "url": DEFAULT_URL, "queue": "high", "retry_after": 7200},
        "other": {"driver": "redis", "url": OTHER_URL, "retry_after": 600},
        "rabbitmq": {"driver": "rabbitmq", "url": AMQP_URL, "queue": "jobs"},
        "inline": {"driver": "sync"},
    },
}


class RecordingApp(Celery):
    """A Celery app whose broker publish (the external boundary) is recorded instead."""

    def __init__(self) -> None:
        super().__init__("fiction-kit-connections", set_as_current=False)
        self.sent: list[dict[str, Any]] = []

    def send_task(
        self, name: str, *args: Any, **kwargs: Any
    ) -> Any:  # records instead of publishing
        connection = kwargs.get("connection")
        self.sent.append(
            {
                "name": name,
                "args": kwargs["args"],
                "queue": kwargs["queue"],
                "url": connection.as_uri(include_password=True) if connection else None,
                "transport_options": connection.transport_options if connection else None,
            }
        )


@pytest.fixture(autouse=True)
def clear_job_log() -> Iterator[None]:
    jobs.handled.clear()
    jobs.failures.clear()
    yield
    jobs.handled.clear()
    jobs.failures.clear()


@pytest.fixture
def app() -> Iterator[RecordingApp]:
    recording = RecordingApp()
    recording.conf.update(broker_url=DEFAULT_URL)
    yield recording
    recording.close()


def test_the_default_sync_connection_runs_jobs_immediately() -> None:
    connection = get_connection()

    connection.send(sign_job(RecordJob("now")))

    assert isinstance(connection, SyncConnection)
    assert jobs.handled == [("record", "now")]


def test_sync_jobs_fail_like_worker_jobs() -> None:
    with pytest.raises(JobFailedError):
        get_connection().send(sign_job(FailingJob()))

    assert [name for name, _ in jobs.failures] == ["failed"]


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_get_connection_builds_the_configured_driver(app: RecordingApp) -> None:
    assert isinstance(get_connection(app=app), BrokerConnection)
    assert get_connection("redis", app=app).config.name == "redis"
    assert isinstance(get_connection("rabbitmq", app=app), BrokerConnection)
    assert isinstance(get_connection("inline", app=app), SyncConnection)


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_get_connection_rejects_unknown_names() -> None:
    with pytest.raises(ValueError, match="Unknown queue connection 'rabbit'"):
        get_connection("rabbit")


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_the_default_broker_uses_the_apps_pooled_connection(app: RecordingApp) -> None:
    token = sign_job(RecordJob("x"))

    get_connection(app=app).send(token)

    assert app.sent == [
        {
            "name": RUN_JOB_TASK_NAME,
            "args": (token,),
            "queue": "high",
            "url": None,
            "transport_options": None,
        }
    ]
    assert jobs.handled == []


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_another_broker_gets_its_own_connection_and_visibility_timeout(
    app: RecordingApp,
) -> None:
    get_connection("other", app=app).send("token")

    (sent,) = app.sent
    assert sent["url"] == OTHER_URL
    assert sent["queue"] == "default"
    assert sent["transport_options"] == {"visibility_timeout": 600}


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_rabbitmq_connections_have_no_visibility_timeout(app: RecordingApp) -> None:
    get_connection("rabbitmq", app=app).send("token")

    (sent,) = app.sent
    assert sent["url"] == AMQP_URL
    assert sent["queue"] == "jobs"
    assert sent["transport_options"] == {}


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_send_can_override_the_connections_queue(app: RecordingApp) -> None:
    get_connection(app=app).send("token", queue="audio")

    assert app.sent[0]["queue"] == "audio"


def test_transport_options_follow_retry_after() -> None:
    redis = ConnectionConfig("r", "redis", DEFAULT_URL, "default", retry_after=60)
    rabbit = ConnectionConfig("q", "rabbitmq", AMQP_URL, "default", retry_after=None)

    assert redis.transport_options() == {"visibility_timeout": 60}
    assert rabbit.transport_options() == {}

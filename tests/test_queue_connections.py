import datetime

import pytest
from django.test import override_settings

from fiction_kit.queue.config import ConnectionConfig
from fiction_kit.queue.connections import (
    BrokerConnection,
    SendOptions,
    SyncConnection,
    get_connection,
)
from fiction_kit.queue.payload import sign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME
from tests.conftest import RECORDING_BROKER_URL, RecordingApp, SentTask
from tests.testapp import jobs
from tests.testapp.jobs import FailingJob, JobFailedError, RecordJob

pytestmark = pytest.mark.usefixtures("job_log")

OTHER_URL = "redis://other-host:6379/1"
AMQP_URL = "amqp://guest:guest@localhost:5672//"
QUEUE_CONFIG = {
    "default": "redis",
    "connections": {
        "redis": {
            "driver": "redis",
            "url": RECORDING_BROKER_URL,
            "queue": "high",
            "retry_after": 7200,
        },
        "other": {"driver": "redis", "url": OTHER_URL, "retry_after": 600},
        "rabbitmq": {"driver": "rabbitmq", "url": AMQP_URL, "queue": "jobs"},
        "inline": {"driver": "sync"},
    },
}


def test_the_default_sync_connection_runs_jobs_immediately() -> None:
    connection = get_connection()

    connection.send(sign_job(RecordJob("now")))

    assert isinstance(connection, SyncConnection)
    assert jobs.handled == [("record", "now")]


@pytest.mark.django_db  # the failure is recorded in fiction_failed_jobs
def test_sync_jobs_fail_like_worker_jobs() -> None:
    with pytest.raises(JobFailedError):
        get_connection().send(sign_job(FailingJob()))

    assert [name for name, _ in jobs.failures] == ["failed"]


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_get_connection_builds_the_configured_driver(recording_app: RecordingApp) -> None:
    assert isinstance(get_connection(app=recording_app), BrokerConnection)
    assert get_connection("redis", app=recording_app).config.name == "redis"
    assert isinstance(get_connection("rabbitmq", app=recording_app), BrokerConnection)
    assert isinstance(get_connection("inline", app=recording_app), SyncConnection)


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_broker_connections_default_to_the_current_celery_app(
    recording_app: RecordingApp,
) -> None:
    get_connection().send("token")

    assert len(recording_app.sent) == 1


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_get_connection_rejects_unknown_names() -> None:
    with pytest.raises(ValueError, match="Unknown queue connection 'rabbit'"):
        get_connection("rabbit")


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_the_default_broker_uses_the_apps_pooled_connection(
    recording_app: RecordingApp,
) -> None:
    token = sign_job(RecordJob("x"))

    get_connection(app=recording_app).send(token)

    assert recording_app.sent == [SentTask(name=RUN_JOB_TASK_NAME, args=(token,), queue="high")]
    assert jobs.handled == []


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_another_broker_gets_its_own_connection_and_visibility_timeout(
    recording_app: RecordingApp,
) -> None:
    get_connection("other", app=recording_app).send("token")

    assert recording_app.sent == [
        SentTask(
            name=RUN_JOB_TASK_NAME,
            args=("token",),
            queue="default",
            url=OTHER_URL,
            transport_options={"visibility_timeout": 600},
        )
    ]


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_rabbitmq_connections_have_no_visibility_timeout(recording_app: RecordingApp) -> None:
    get_connection("rabbitmq", app=recording_app).send("token")

    (sent,) = recording_app.sent
    assert (sent.url, sent.queue, sent.transport_options) == (AMQP_URL, "jobs", {})


@override_settings(FICTION={"queue": QUEUE_CONFIG})
def test_send_passes_every_option_to_celery(recording_app: RecordingApp) -> None:
    eta = datetime.datetime(2030, 1, 1, tzinfo=datetime.UTC)

    get_connection("other", app=recording_app).send(
        "token",
        SendOptions(
            queue="audio",
            countdown=30,
            eta=eta,
            label="tests.testapp.jobs:RecordJob",
            soft_time_limit=10,
            time_limit=15,
        ),
    )

    (sent,) = recording_app.sent
    assert (sent.queue, sent.countdown, sent.eta, sent.shadow) == (
        "audio",
        30,
        eta,
        "tests.testapp.jobs:RecordJob",
    )
    assert (sent.soft_time_limit, sent.time_limit) == (10, 15)


def test_transport_options_follow_retry_after() -> None:
    redis = ConnectionConfig("r", "redis", RECORDING_BROKER_URL, "default", retry_after=60)
    rabbit = ConnectionConfig("q", "rabbitmq", AMQP_URL, "default", retry_after=None)

    assert redis.transport_options() == {"visibility_timeout": 60}
    assert rabbit.transport_options() == {}

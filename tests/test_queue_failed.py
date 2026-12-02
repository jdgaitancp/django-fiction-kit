"""Recording jobs that failed for good in ``fiction_failed_jobs``."""

import datetime
import json
import logging
from collections.abc import Iterator

import pytest
from celery import Celery
from django.core.management import call_command
from django.db import connection, transaction
from django.test import override_settings
from django.utils import timezone

from fiction_kit import signing
from fiction_kit.queue import PendingDispatch, execution
from fiction_kit.queue.celery_config import CONNECTION_SETTING, JSON_ONLY
from fiction_kit.queue.execution import JobDeadlinePassed, RetryRequested
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.payload import sign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME
from fiction_kit.serialization import InvalidPayload
from fiction_kit.signing import InvalidSignature
from tests.testapp import jobs
from tests.testapp.jobs import CountsFailedRows, FailingJob, FlakyJob, JobFailedError, RecordJob

pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db]

ORIGIN = Origin(connection="redis", queue="emails")
FORGED_TOKEN = '{"job": "tests.testapp.jobs:FailingJob", "data": {}}:forged'
SECRET = "topsecret-personal-data"
TWO_QUEUES = {
    "default": "redis",
    "connections": {
        "redis": {"driver": "redis", "url": "redis://localhost:6379/9", "queue": "emails"},
        "local": {"driver": "sync"},
    },
}


def run_final_attempt(token: object, origin: Origin = ORIGIN) -> None:
    execution.run(token, origin=origin, attempt=1, allow_retry=True, default_tries=1)


def test_a_job_that_runs_out_of_attempts_is_recorded() -> None:
    token = sign_job(FailingJob())
    before = timezone.now()

    with pytest.raises(JobFailedError):
        run_final_attempt(token)

    row = FailedJob.objects.get()
    assert (row.connection, row.queue, row.payload) == ("redis", "emails", token)
    assert row.exception.startswith("Traceback (most recent call last):")
    assert row.exception.rstrip().endswith("tests.testapp.jobs.JobFailedError: handle broke")
    assert before <= row.failed_at <= timezone.now()


def test_an_attempt_that_will_be_retried_is_not_recorded() -> None:
    with pytest.raises(RetryRequested):
        execution.run(sign_job(FlakyJob(failures=9)), origin=ORIGIN, attempt=1, allow_retry=True)

    assert not FailedJob.objects.exists()


def test_a_successful_job_is_not_recorded() -> None:
    run_final_attempt(sign_job(RecordJob("ok")))

    assert not FailedJob.objects.exists()


def test_a_job_past_its_deadline_is_recorded() -> None:
    deadline = timezone.now() - datetime.timedelta(seconds=1)

    with pytest.raises(JobDeadlinePassed):
        run_final_attempt(sign_job(FailingJob(), retry_until=deadline))

    assert "JobDeadlinePassed" in FailedJob.objects.get().exception


def test_the_row_is_written_before_failed_runs() -> None:
    with pytest.raises(JobFailedError):
        run_final_attempt(sign_job(CountsFailedRows()))

    assert jobs.handled == [("failed_rows", 1)]


def test_a_forged_token_is_recorded_as_received_without_running_anything() -> None:
    with pytest.raises(InvalidSignature):
        run_final_attempt(FORGED_TOKEN)

    row = FailedJob.objects.get()
    assert (row.connection, row.queue, row.payload) == ("redis", "emails", FORGED_TOKEN)
    assert "InvalidSignature" in row.exception
    assert jobs.failures == []


def test_a_message_that_isnt_a_string_is_recorded_as_json() -> None:
    message = {"job": "x", "secret": SECRET}

    with pytest.raises(TypeError):
        run_final_attempt(message)

    row = FailedJob.objects.get()
    assert json.loads(row.payload) == message
    # The error explains the problem without echoing what was received.
    assert SECRET not in row.exception


def test_a_message_that_isnt_json_is_recorded_by_type_only() -> None:
    with pytest.raises(TypeError):
        run_final_attempt(object())

    assert FailedJob.objects.get().payload == "<unserializable object>"


def test_a_validly_signed_but_unrunnable_payload_is_recorded() -> None:
    token = signing.sign(
        {"job": "tests.testapp.jobs:NotAJob", "data": {}, "retry_until": None}, purpose="queue"
    )

    with pytest.raises(InvalidPayload):
        run_final_attempt(token)

    assert "InvalidPayload" in FailedJob.objects.get().exception


def test_the_null_driver_records_nothing() -> None:
    null_driver = {"queue": {**TWO_QUEUES, "failed": {"driver": "null"}}}

    with override_settings(FICTION=null_driver), pytest.raises(JobFailedError):
        run_final_attempt(sign_job(FailingJob()))

    assert not FailedJob.objects.exists()
    assert [name for name, _ in jobs.failures] == ["failed"]


@pytest.fixture
def missing_table(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Make inserts hit a table that doesn't exist, as when migrations haven't run."""
    monkeypatch.setattr(FailedJob._meta, "db_table", "fiction_missing_table")
    yield


@pytest.mark.usefixtures("missing_table")
def test_when_recording_fails_it_is_logged_and_failed_still_runs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="fiction_kit.queue"), pytest.raises(JobFailedError):
        run_final_attempt(sign_job(FailingJob()))

    assert [name for name, _ in jobs.failures] == ["failed"]
    assert caplog.messages == [
        "Couldn't record a failed job from redis/emails (JobFailedError) in fiction_missing_table."
    ]
    assert caplog.records[0].exc_info is not None


@pytest.mark.usefixtures("missing_table")
def test_a_failed_insert_leaves_the_surrounding_transaction_usable() -> None:
    with transaction.atomic():
        with pytest.raises(JobFailedError):
            run_final_attempt(sign_job(FailingJob()))
        # Without a savepoint, Postgres would refuse every query until the rollback.
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            assert cursor.fetchone() == (1,)


def test_a_failure_on_the_sync_connection_is_recorded() -> None:
    sync_default = {"queue": {**TWO_QUEUES, "default": "local"}}

    with override_settings(FICTION=sync_default), pytest.raises(JobFailedError):
        PendingDispatch(FailingJob()).on_queue("reports").before_commit().dispatch()

    row = FailedJob.objects.get()
    assert (row.connection, row.queue) == ("local", "reports")


def test_dispatch_sync_records_where_the_job_would_have_been_queued() -> None:
    with override_settings(FICTION={"queue": TWO_QUEUES}), pytest.raises(JobFailedError):
        PendingDispatch(FailingJob()).dispatch_sync()

    row = FailedJob.objects.get()
    assert (row.connection, row.queue) == ("redis", "emails")


def test_dispatch_sync_rejects_an_unknown_connection_before_running() -> None:
    job = RecordJob("never")
    job.connection = "reddis"

    with pytest.raises(ValueError, match="Unknown queue connection 'reddis'"):
        PendingDispatch(job).dispatch_sync()

    assert jobs.handled == []


@pytest.fixture
def eager_app() -> Iterator[Celery]:
    app = Celery("fiction-kit-failed-tests", set_as_current=False)
    app.conf.update(JSON_ONLY, task_always_eager=True, task_default_queue="fallback")
    yield app
    app.close()


def test_run_job_records_the_workers_connection(eager_app: Celery) -> None:
    eager_app.conf.update({CONNECTION_SETTING: "redis"})

    with pytest.raises(JobFailedError):
        eager_app.tasks[RUN_JOB_TASK_NAME].apply_async(args=(sign_job(FailingJob()),)).get()

    row = FailedJob.objects.get()
    # Eager runs have no delivery info, so the app's default queue stands in.
    assert (row.connection, row.queue) == ("redis", "fallback")


def test_run_job_falls_back_to_the_default_connection(eager_app: Celery) -> None:
    with pytest.raises(InvalidSignature):
        eager_app.tasks[RUN_JOB_TASK_NAME].apply_async(args=(FORGED_TOKEN,)).get()

    row = FailedJob.objects.get()
    assert (row.connection, row.payload) == ("sync", FORGED_TOKEN)


def test_a_failed_job_prints_without_its_payload() -> None:
    row = FailedJob.objects.create(
        connection="redis", queue="emails", payload=SECRET, exception="JobFailedError"
    )

    assert str(row) == f"Failed job {row.pk} (redis/emails)"
    assert SECRET not in repr(row)


def test_newest_failures_come_first() -> None:
    now = timezone.now()
    old = FailedJob.objects.create(
        connection="c",
        queue="q",
        payload="p",
        exception="e",
        failed_at=now - datetime.timedelta(hours=1),
    )
    new = FailedJob.objects.create(
        connection="c", queue="q", payload="p", exception="e", failed_at=now
    )

    assert list(FailedJob.objects.all()) == [new, old]


def test_migrations_match_the_models() -> None:
    call_command("makemigrations", "fiction_kit", "--check", "--dry-run", verbosity=0)

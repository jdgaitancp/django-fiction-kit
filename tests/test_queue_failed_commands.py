"""``queue:failed``, ``queue:retry``, ``queue:forget``, ``queue:flush``, ``queue:prune-failed``."""

import datetime
import uuid
from collections.abc import Iterator
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from kombu.exceptions import OperationalError

from fiction_kit.queue import Job
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.payload import sign_job, unsign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME
from tests.conftest import RECORDING_BROKER_URL, RecordingApp
from tests.testapp import jobs
from tests.testapp.jobs import DeadlineJob, FailingJob, RecordJob, SendWelcome, UniqueJob
from tests.testapp.models import Author

pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db]

SECRET = "topsecret-personal-data"
FORGED_TOKEN = '{"job": "tests.testapp.jobs:RecordJob", "data": {}, "retry_until": null}:forged'
QUEUE_CONFIG = {
    "default": "redis",
    "connections": {
        "redis": {"driver": "redis", "url": RECORDING_BROKER_URL},
        "local": {"driver": "sync"},
    },
}


@pytest.fixture(autouse=True)
def queue_config() -> Iterator[None]:
    with override_settings(FICTION={"queue": QUEUE_CONFIG}):
        yield


def fiction(*args: str) -> tuple[str, str]:
    stdout, stderr = StringIO(), StringIO()
    call_command("fiction", *args, stdout=stdout, stderr=stderr, no_color=True)
    return stdout.getvalue(), stderr.getvalue()


def failed_row(
    job: Job | None = None,
    *,
    token: str | None = None,
    connection: str = "redis",
    queue: str = "emails",
    age: datetime.timedelta = datetime.timedelta(0),
) -> FailedJob:
    payload = token if token is not None else sign_job(job or RecordJob("again"))
    return FailedJob.objects.create(
        connection=connection,
        queue=queue,
        payload=payload,
        exception="Traceback ...\nJobFailedError: handle broke\n",
        failed_at=timezone.now() - age,
    )


# --- queue:failed ------------------------------------------------------------------------


def test_failed_says_when_there_is_nothing_to_show() -> None:
    assert fiction("queue:failed")[0] == "No failed jobs.\n"


def test_failed_lists_rows_newest_first_without_payloads() -> None:
    old = failed_row(RecordJob(SECRET), age=datetime.timedelta(hours=2))
    new = failed_row(FailingJob(), connection="local", queue="reports")

    output = fiction("queue:failed")[0]

    lines = output.splitlines()
    assert lines[0].split() == ["Failed", "at", "ID", "Connection@Queue", "Job"]
    assert str(new.pk) in lines[1]
    assert "local@reports" in lines[1]
    assert "tests.testapp.jobs:FailingJob" in lines[1]
    assert str(old.pk) in lines[2]
    assert "tests.testapp.jobs:RecordJob" in lines[2]
    assert timezone.localtime(old.failed_at).strftime("%Y-%m-%d %H:%M:%S") in lines[2]
    assert SECRET not in output


def test_failed_marks_payloads_it_cant_trust() -> None:
    failed_row(token=FORGED_TOKEN)

    output = fiction("queue:failed")[0]

    assert "(invalid payload)" in output
    assert "RecordJob" not in output


# --- queue:retry -------------------------------------------------------------------------


def sent_values(app: RecordingApp) -> list[str]:
    """The values of the RecordJobs ``app`` was sent, in order."""
    values = []
    for sent in app.sent:
        job = unsign_job(sent.args[0]).job
        assert isinstance(job, RecordJob)
        values.append(job.value)
    return values


def retry_errors(*args: str) -> str:
    stderr = StringIO()
    with pytest.raises(CommandError, match="couldn't be retried"):
        call_command("fiction", "queue:retry", *args, stderr=stderr, no_color=True)
    return stderr.getvalue()


def test_retry_sends_the_job_back_to_its_connection_and_queue(
    recording_app: RecordingApp,
) -> None:
    row = failed_row(RecordJob("again"))

    output = fiction("queue:retry", str(row.pk))[0]

    (sent,) = recording_app.sent
    assert (sent.name, sent.queue, sent.url) == (RUN_JOB_TASK_NAME, "emails", None)
    assert sent.shadow == "tests.testapp.jobs:RecordJob"
    assert sent_values(recording_app) == ["again"]
    assert not FailedJob.objects.exists()
    assert output == f"Retried failed job {row.pk}.\n"


def test_retry_recomputes_the_deadline(recording_app: RecordingApp) -> None:
    passed = timezone.now() - datetime.timedelta(minutes=5)
    extended = timezone.now() + datetime.timedelta(hours=1)
    row = failed_row(token=sign_job(DeadlineJob("late", extended), retry_until=passed))

    fiction("queue:retry", str(row.pk))

    assert unsign_job(recording_app.sent[0].args[0]).retry_until == extended


def test_retry_all_retries_every_row_oldest_first(recording_app: RecordingApp) -> None:
    failed_row(RecordJob("second"), age=datetime.timedelta(hours=1))
    failed_row(RecordJob("first"), age=datetime.timedelta(hours=2))

    fiction("queue:retry", "all")

    assert sent_values(recording_app) == ["first", "second"]
    assert not FailedJob.objects.exists()


def test_retry_with_queue_retries_only_that_queue(recording_app: RecordingApp) -> None:
    failed_row(RecordJob("email"), queue="emails")
    kept = failed_row(RecordJob("report"), queue="reports")

    fiction("queue:retry", "--queue=emails")

    assert [sent.queue for sent in recording_app.sent] == ["emails"]
    assert list(FailedJob.objects.all()) == [kept]


def test_retry_combines_ids_and_queue(recording_app: RecordingApp) -> None:
    failed_row(RecordJob("email"), queue="emails")
    report = failed_row(RecordJob("report"), queue="reports")
    failed_row(RecordJob("audio"), queue="audio")

    fiction("queue:retry", str(report.pk), "--queue=emails")

    assert sorted(sent.queue or "" for sent in recording_app.sent) == ["emails", "reports"]
    assert [row.queue for row in FailedJob.objects.all()] == ["audio"]


def test_retry_runs_a_sync_row_now(recording_app: RecordingApp) -> None:
    row = failed_row(RecordJob("inline"), connection="local")

    fiction("queue:retry", str(row.pk))

    assert jobs.handled == [("record", "inline")]
    assert recording_app.sent == []
    assert not FailedJob.objects.exists()


def test_a_sync_job_that_fails_again_keeps_only_its_original_row() -> None:
    row = failed_row(FailingJob(), connection="local")

    errors = retry_errors(str(row.pk))

    assert errors == f"Couldn't retry failed job {row.pk}: JobFailedError.\n"

    assert list(FailedJob.objects.all()) == [row]


def test_retry_reports_the_class_of_an_error_raised_while_sending(
    recording_app: RecordingApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = failed_row(RecordJob("again"))

    def broker_down(*args: object, **kwargs: object) -> None:
        raise OperationalError(f"connection refused {SECRET}")

    monkeypatch.setattr(recording_app, "send_task", broker_down)

    errors = retry_errors(str(row.pk))

    # The class only: an error's message may hold job data.
    assert errors == f"Couldn't retry failed job {row.pk}: OperationalError.\n"
    assert list(FailedJob.objects.all()) == [row]


def test_a_forged_row_is_refused_and_kept(recording_app: RecordingApp) -> None:
    row = failed_row(token=FORGED_TOKEN)

    errors = retry_errors(str(row.pk))

    assert errors == (
        f"Couldn't retry failed job {row.pk}: its payload can't be run "
        "(Payload signature is invalid.).\n"
    )
    assert recording_app.sent == []
    assert list(FailedJob.objects.all()) == [row]


def test_a_row_whose_model_was_deleted_is_refused(recording_app: RecordingApp) -> None:
    author = Author.objects.create(name="Ada")
    row = failed_row(SendWelcome(author))
    author.delete()

    errors = retry_errors(str(row.pk))

    assert "testapp.author referenced by the payload no longer exists" in errors
    assert list(FailedJob.objects.all()) == [row]


def test_a_row_whose_connection_is_gone_is_refused(recording_app: RecordingApp) -> None:
    row = failed_row(connection="old-redis")

    errors = retry_errors(str(row.pk))

    assert "Unknown queue connection 'old-redis'" in errors
    assert recording_app.sent == []
    assert list(FailedJob.objects.all()) == [row]


def test_retry_refuses_a_unique_job_already_queued_again(recording_app: RecordingApp) -> None:
    cache.clear()
    # Tests here run inside a transaction: before_commit() sends (and locks) at once.
    UniqueJob(7).before_commit().dispatch()
    row = failed_row(UniqueJob(7))

    try:
        errors = retry_errors(str(row.pk))
    finally:
        cache.clear()

    assert errors == (
        f"Couldn't retry failed job {row.pk}: an identical unique job is already queued.\n"
    )
    assert len(recording_app.sent) == 1
    assert list(FailedJob.objects.all()) == [row]


def test_unknown_and_malformed_ids_are_reported_and_the_rest_retried(
    recording_app: RecordingApp,
) -> None:
    row = failed_row()
    unknown = str(uuid.uuid4())

    stderr = StringIO()
    with pytest.raises(CommandError, match="2 failed jobs couldn't be retried"):
        call_command("fiction", "queue:retry", unknown, "not-a-uuid", str(row.pk), stderr=stderr)

    assert stderr.getvalue().splitlines() == [
        f"No failed job with ID {unknown}.",
        "No failed job with ID not-a-uuid.",
    ]
    assert len(recording_app.sent) == 1
    assert not FailedJob.objects.exists()


def test_retry_needs_something_to_retry() -> None:
    with pytest.raises(CommandError, match="Give failed job IDs, 'all', or --queue"):
        fiction("queue:retry")


def test_retry_all_with_nothing_failed_says_so() -> None:
    assert fiction("queue:retry", "all")[0] == "No failed jobs to retry.\n"


# --- queue:forget ------------------------------------------------------------------------


def test_forget_deletes_one_row() -> None:
    row = failed_row()
    kept = failed_row()

    assert fiction("queue:forget", str(row.pk))[0] == f"Deleted failed job {row.pk}.\n"
    assert list(FailedJob.objects.all()) == [kept]


@pytest.mark.parametrize("job_id", [str(uuid.uuid4()), "not-a-uuid"])
def test_forget_rejects_an_unknown_id(job_id: str) -> None:
    with pytest.raises(CommandError, match=f"No failed job with ID {job_id}"):
        fiction("queue:forget", job_id)


# --- queue:flush -------------------------------------------------------------------------


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the user types at prompts; running out means end of input."""
    typed: list[str] = []

    def fake_input(prompt: str) -> str:
        if not typed:
            raise EOFError
        return typed.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    return typed


@pytest.mark.parametrize("answer", ["y", "yes", " YES "])
def test_flush_deletes_everything_once_confirmed(answers: list[str], answer: str) -> None:
    failed_row()
    failed_row()
    answers.append(answer)

    assert fiction("queue:flush")[0] == "Deleted 2 failed jobs.\n"
    assert not FailedJob.objects.exists()


@pytest.mark.parametrize("answer", ["", "n", "no", "maybe"])
def test_flush_keeps_everything_unless_confirmed(answers: list[str], answer: str) -> None:
    failed_row()
    answers.append(answer)

    assert fiction("queue:flush")[0] == "Flush cancelled.\n"
    assert FailedJob.objects.count() == 1


def test_flush_without_a_terminal_is_cancelled(answers: list[str]) -> None:
    failed_row()

    assert fiction("queue:flush")[0] == "Flush cancelled.\n"
    assert FailedJob.objects.count() == 1


def test_flush_force_skips_the_prompt(answers: list[str]) -> None:
    failed_row()

    assert fiction("queue:flush", "--force")[0] == "Deleted 1 failed job.\n"
    assert not FailedJob.objects.exists()


def test_flush_with_nothing_failed_doesnt_ask(answers: list[str]) -> None:
    assert fiction("queue:flush")[0] == "No failed jobs to flush.\n"


# --- queue:prune-failed ------------------------------------------------------------------


def test_prune_deletes_rows_older_than_24_hours_by_default() -> None:
    failed_row(age=datetime.timedelta(hours=25))
    recent = failed_row(age=datetime.timedelta(hours=23))

    assert fiction("queue:prune-failed")[0] == "Deleted 1 failed job older than 24 hours.\n"
    assert list(FailedJob.objects.all()) == [recent]


def test_prune_takes_hours() -> None:
    failed_row(age=datetime.timedelta(hours=2))
    failed_row(age=datetime.timedelta(hours=3))

    assert fiction("queue:prune-failed", "--hours=1")[0] == (
        "Deleted 2 failed jobs older than 1 hour.\n"
    )
    assert not FailedJob.objects.exists()


@pytest.mark.parametrize("hours", ["-1", "soon"])
def test_prune_rejects_invalid_hours(hours: str) -> None:
    with pytest.raises(CommandError, match="--hours"):
        fiction("queue:prune-failed", f"--hours={hours}")


# --- listing -----------------------------------------------------------------------------


def test_the_failed_job_commands_are_listed() -> None:
    output = fiction("list")[0]

    for name in [
        "queue:failed",
        "queue:retry",
        "queue:forget",
        "queue:flush",
        "queue:prune-failed",
    ]:
        assert name in output

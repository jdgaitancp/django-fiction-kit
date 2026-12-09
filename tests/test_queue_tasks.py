import logging
from collections.abc import Iterator

import pytest
from celery import Celery

from fiction_kit.queue import execution
from fiction_kit.queue.celery_config import (
    DEFAULT_TIMEOUT_SETTING,
    DEFAULT_TRIES_SETTING,
    JSON_ONLY,
)
from fiction_kit.queue.payload import sign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME, run_job
from fiction_kit.signing import InvalidSignature
from tests.testapp import jobs
from tests.testapp.jobs import (
    AlternatingJob,
    BrokenFailedHook,
    FailingJob,
    FlakyJob,
    JobFailedError,
    RecordJob,
    SendWelcome,
    attempts,
)
from tests.testapp.models import Author

FORGED_TOKEN = '{"job": "tests.testapp.jobs:FailingJob", "data": {}}:forged'

# Jobs that fail for good are recorded in fiction_failed_jobs.
pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db]


@pytest.fixture
def eager_app() -> Iterator[Celery]:
    """A throwaway Celery app running tasks in-process, like a project's own app would."""
    app = Celery("fiction-kit-tests", set_as_current=False)
    # Not task_eager_propagates: it makes eager mode raise Celery's Retry signal instead of
    # retrying like a worker. Errors surface through result.get() instead.
    app.conf.update(JSON_ONLY, task_always_eager=True)
    yield app
    app.close()


@pytest.fixture
def author(db: None) -> Author:
    return Author.objects.create(name="Ada")


def test_run_job_is_registered_by_name_and_forces_json() -> None:
    assert run_job.name == RUN_JOB_TASK_NAME == "fiction_kit.run_job"
    assert run_job.serializer == "json"


def test_run_job_uses_late_acks_so_a_crashed_worker_redelivers() -> None:
    assert run_job.acks_late is True
    assert run_job.reject_on_worker_lost is True


def test_json_only_config_refuses_every_other_content_type() -> None:
    assert JSON_ONLY == {
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "result_accept_content": ["json"],
    }


def test_run_job_rebuilds_the_job_and_calls_handle(eager_app: Celery, author: Author) -> None:
    token = sign_job(SendWelcome(author, greeting="Hi"))
    jobs.handled.clear()
    # shared_task attaches to every app, so the project's own app finds it by name.
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    result = task.apply_async(args=(token,))

    assert jobs.handled == [("handle", (author, "Hi"))]
    # Nothing from the payload is returned, so the result backend never stores it.
    assert result.get() is None


def test_a_failing_job_calls_failed_then_reraises() -> None:
    with pytest.raises(JobFailedError) as error:
        run_job(sign_job(FailingJob()))

    assert jobs.failures == [("failed", error.value)]


def test_an_error_in_failed_is_logged_and_the_job_error_still_raises(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="fiction_kit.queue"), pytest.raises(JobFailedError):
        run_job(sign_job(BrokenFailedHook()))

    assert caplog.messages == [
        "tests.testapp.jobs:BrokenFailedHook.failed() raised RuntimeError while handling "
        "JobFailedError."
    ]
    (record,) = caplog.records
    # The hook's own traceback, so a broken failed() can be debugged.
    assert record.exc_info is not None
    assert isinstance(record.exc_info[1], RuntimeError)


def test_a_forged_token_runs_nothing(eager_app: Celery) -> None:
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    with pytest.raises(InvalidSignature):
        task.apply_async(args=(FORGED_TOKEN,)).get()

    assert jobs.failures == []


def test_celerys_retry_limit_never_cuts_in() -> None:
    # Fiction Kit counts attempts itself (tries, max_exceptions, retry_until).
    assert run_job.max_retries is None


def test_a_flaky_job_is_retried_until_it_succeeds(eager_app: Celery) -> None:
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    task.apply_async(args=(sign_job(FlakyJob(failures=2)),)).get()

    assert attempts() == 3
    assert jobs.failures == []


def test_a_job_that_keeps_failing_runs_tries_times_then_fails(eager_app: Celery) -> None:
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    with pytest.raises(JobFailedError):
        task.apply_async(args=(sign_job(FlakyJob(failures=99)),)).get()

    assert attempts() == FlakyJob.tries
    assert [name for name, _ in jobs.failures] == ["failed"]


def test_run_job_reads_the_workers_default_tries_from_the_app(eager_app: Celery) -> None:
    eager_app.conf.update({DEFAULT_TRIES_SETTING: 2})
    job = FlakyJob(failures=99)
    job.tries = None

    with pytest.raises(JobFailedError):
        eager_app.tasks[RUN_JOB_TASK_NAME].apply_async(args=(sign_job(job),)).get()

    assert attempts() == 2


def test_the_exception_count_travels_between_attempts_and_releases_dont_add_to_it(
    eager_app: Celery,
) -> None:
    # Odd attempts release, even ones raise; max_exceptions = 2 and tries = 0.
    with pytest.raises(JobFailedError):
        eager_app.tasks[RUN_JOB_TASK_NAME].apply_async(args=(sign_job(AlternatingJob()),)).get()

    # Attempts 2 and 4 raised: the second exception ends the job, after 4 attempts.
    assert attempts() == 4
    assert [name for name, _ in jobs.failures] == ["failed"]


def test_run_job_passes_the_workers_timeout_to_middleware(
    eager_app: Celery, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[int | None] = []
    monkeypatch.setattr(
        RecordJob, "handle", lambda job: seen.append(execution.attempt_time_limit())
    )
    eager_app.conf.update({DEFAULT_TIMEOUT_SETTING: 90})

    eager_app.tasks[RUN_JOB_TASK_NAME].apply_async(args=(sign_job(RecordJob("x")),)).get()

    assert seen == [90]

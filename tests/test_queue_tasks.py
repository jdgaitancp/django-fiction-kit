import logging
from collections.abc import Iterator

import pytest
from celery import Celery

from fiction_kit.queue.celery_config import JSON_ONLY
from fiction_kit.queue.payload import sign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME, run_job
from fiction_kit.signing import InvalidSignature
from tests.testapp import jobs
from tests.testapp.jobs import BrokenFailedHook, FailingJob, JobFailedError, SendWelcome
from tests.testapp.models import Author

FORGED_TOKEN = '{"job": "tests.testapp.jobs:FailingJob", "data": {}}:forged'


@pytest.fixture(autouse=True)
def clear_job_log() -> Iterator[None]:
    jobs.handled.clear()
    jobs.failures.clear()
    yield
    jobs.handled.clear()
    jobs.failures.clear()


@pytest.fixture
def eager_app() -> Iterator[Celery]:
    """A throwaway Celery app running tasks in-process, like a project's own app would."""
    app = Celery("fiction-kit-tests", set_as_current=False)
    app.conf.update(JSON_ONLY, task_always_eager=True, task_eager_propagates=True)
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
        task.apply_async(args=(FORGED_TOKEN,))

    assert jobs.failures == []

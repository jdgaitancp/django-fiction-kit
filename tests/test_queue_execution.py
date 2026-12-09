"""Retry decisions, through the worker's execution entry point."""

import datetime

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

from fiction_kit.queue import execution
from fiction_kit.queue.execution import JobDeadlinePassed, RetryRequested
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.payload import sign_job
from tests.testapp import jobs
from tests.testapp.jobs import FlakyJob, JobFailedError, RecordJob, TimesOutJob

# Jobs that fail for good are recorded in fiction_failed_jobs.
pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db]

FAR_FUTURE = datetime.timedelta(hours=1)
ORIGIN = Origin(connection="redis", queue="default")


def flaky(**options: object) -> FlakyJob:
    """A job that always fails, with instance option overrides."""
    job = FlakyJob(failures=1000)
    for name, value in options.items():
        setattr(job, name, value)
    return job


def run_attempt(job: FlakyJob, attempt: int, deadline: datetime.datetime | None = None) -> None:
    # A FlakyJob raises on every attempt, so each earlier attempt was an exception.
    execution.run(
        sign_job(job, retry_until=deadline),
        origin=ORIGIN,
        attempt=attempt,
        exceptions=attempt - 1,
        allow_retry=True,
    )


def failed_with() -> list[type[BaseException]]:
    return [type(exc) for _, exc in jobs.failures]


@pytest.mark.parametrize(
    ("backoff", "attempt", "countdown"),
    [
        (0, 1, 0),
        (7, 1, 7),
        (7, 4, 7),
        ([1, 5, 10], 1, 1),
        ([1, 5, 10], 2, 5),
        ([1, 5, 10], 3, 10),
        ([1, 5, 10], 9, 10),
    ],
)
def test_backoff_sets_the_countdown_of_each_retry(
    backoff: int | list[int], attempt: int, countdown: int
) -> None:
    with pytest.raises(RetryRequested) as retry:
        run_attempt(flaky(tries=0, backoff=backoff), attempt)

    assert retry.value.countdown == countdown
    assert isinstance(retry.value.__cause__, JobFailedError)
    assert jobs.failures == []


@pytest.mark.parametrize(("tries", "attempt"), [(3, 1), (3, 2)])
def test_a_job_retries_while_tries_remain(tries: int, attempt: int) -> None:
    with pytest.raises(RetryRequested):
        run_attempt(flaky(tries=tries), attempt)


@pytest.mark.parametrize(("tries", "attempt"), [(3, 3), (1, 1), (None, 1)])
def test_the_last_attempt_calls_failed_and_reraises(tries: int | None, attempt: int) -> None:
    with pytest.raises(JobFailedError):
        run_attempt(flaky(tries=tries), attempt)

    assert failed_with() == [JobFailedError]


def test_tries_zero_retries_forever() -> None:
    with pytest.raises(RetryRequested):
        run_attempt(flaky(tries=0), attempt=10_000)


def test_max_exceptions_caps_the_attempts() -> None:
    with pytest.raises(JobFailedError):
        run_attempt(flaky(tries=10, max_exceptions=2), attempt=2)

    assert failed_with() == [JobFailedError]


def test_a_deadline_overrides_tries_like_laravel() -> None:
    deadline = timezone.now() + FAR_FUTURE

    with pytest.raises(RetryRequested):
        run_attempt(flaky(tries=1), attempt=5, deadline=deadline)


def test_max_exceptions_still_applies_with_a_deadline() -> None:
    deadline = timezone.now() + FAR_FUTURE

    with pytest.raises(JobFailedError):
        run_attempt(flaky(max_exceptions=2), attempt=2, deadline=deadline)


def test_a_retry_that_would_land_past_the_deadline_fails_now() -> None:
    deadline = timezone.now() + datetime.timedelta(seconds=30)

    with pytest.raises(JobFailedError):
        run_attempt(flaky(tries=0, backoff=60), attempt=1, deadline=deadline)

    assert failed_with() == [JobFailedError]


def test_a_passed_deadline_fails_the_job_without_running_it() -> None:
    deadline = timezone.now() - datetime.timedelta(seconds=1)

    with pytest.raises(JobDeadlinePassed):
        run_attempt(flaky(), attempt=2, deadline=deadline)

    assert jobs.handled == []
    assert failed_with() == [JobDeadlinePassed]


def test_a_soft_timeout_is_a_failure_like_any_other() -> None:
    with pytest.raises(RetryRequested) as retry:
        execution.run(sign_job(TimesOutJob()), origin=ORIGIN, attempt=1, allow_retry=True)

    assert isinstance(retry.value.__cause__, SoftTimeLimitExceeded)


def test_without_allow_retry_a_failure_is_final() -> None:
    with pytest.raises(JobFailedError):
        execution.run(sign_job(flaky(tries=5)), origin=ORIGIN)

    assert failed_with() == [JobFailedError]


def test_a_successful_job_neither_retries_nor_fails() -> None:
    execution.run(sign_job(RecordJob("ok")), origin=ORIGIN, attempt=1, allow_retry=True)

    assert jobs.handled == [("record", "ok")]
    assert jobs.failures == []


@pytest.mark.parametrize(("attempt", "retried"), [(1, True), (2, True), (3, False)])
def test_jobs_without_tries_use_the_workers_default(attempt: int, retried: bool) -> None:
    token = sign_job(flaky(tries=None))
    expected = RetryRequested if retried else JobFailedError

    with pytest.raises(expected):
        execution.run(token, origin=ORIGIN, attempt=attempt, allow_retry=True, default_tries=3)


def test_a_jobs_own_tries_beat_the_workers_default() -> None:
    with pytest.raises(JobFailedError):
        execution.run(
            sign_job(flaky(tries=1)), origin=ORIGIN, attempt=1, allow_retry=True, default_tries=5
        )

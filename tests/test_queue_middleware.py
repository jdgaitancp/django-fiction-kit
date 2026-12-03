"""The job middleware pipeline, ``Job.release()`` and how releases count."""

import datetime

import pytest
from django.utils import timezone

from fiction_kit.queue import PendingDispatch, execution
from fiction_kit.queue.execution import (
    JobDeadlinePassed,
    JobReleased,
    MaxAttemptsExceeded,
    RetryRequested,
)
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.jobs import ReleaseRequested
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.payload import sign_job
from fiction_kit.serialization import InvalidPayload
from tests.testapp import jobs
from tests.testapp.jobs import (
    FlakyJob,
    JobFailedError,
    LayeredJob,
    NotMiddlewareJob,
    RecordJob,
    ReleasingJob,
)

pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db]

ORIGIN = Origin(connection="redis", queue="default")


def run_attempt(
    token: str,
    *,
    attempt: int = 1,
    exceptions: int = 0,
    default_tries: int = 1,
) -> None:
    execution.run(
        token,
        origin=ORIGIN,
        attempt=attempt,
        exceptions=exceptions,
        allow_retry=True,
        default_tries=default_tries,
    )


def releasing(delay: int = 5, **options: object) -> ReleasingJob:
    job = ReleasingJob(delay)
    for name, value in options.items():
        setattr(job, name, value)
    return job


def failed_with() -> list[type[BaseException]]:
    return [type(exc) for _, exc in jobs.failures]


# --- The pipeline ------------------------------------------------------------------------


def test_middleware_wraps_handle_in_the_order_listed() -> None:
    run_attempt(sign_job(LayeredJob("x", ["a", "b"])))

    assert jobs.handled == [
        ("before", "a"),
        ("before", "b"),
        ("handle", "x"),
        ("after", "b"),
        ("after", "a"),
    ]


def test_a_job_without_middleware_just_runs() -> None:
    run_attempt(sign_job(LayeredJob("x", [])))

    assert jobs.handled == [("handle", "x")]


def test_middleware_that_doesnt_call_next_skips_the_job_without_failing_it() -> None:
    run_attempt(sign_job(LayeredJob("x", ["a", "gate", "b"])))

    assert jobs.handled == [("before", "a"), ("gate", "closed"), ("after", "a")]
    assert jobs.failures == []
    assert not FailedJob.objects.exists()


def test_an_exception_in_middleware_is_the_jobs_exception() -> None:
    with pytest.raises(JobFailedError, match="middleware broke"):
        run_attempt(sign_job(LayeredJob("x", ["a", "broken"])))

    assert failed_with() == [JobFailedError]
    assert FailedJob.objects.count() == 1


def test_something_that_isnt_middleware_fails_the_job() -> None:
    with pytest.raises(TypeError, match=r"NotMiddlewareJob\.middleware\(\) returned object"):
        run_attempt(sign_job(NotMiddlewareJob()))

    assert jobs.handled == []
    assert FailedJob.objects.count() == 1


# --- Releasing ---------------------------------------------------------------------------


def test_a_release_requeues_the_job_after_its_delay() -> None:
    with pytest.raises(RetryRequested) as retry:
        run_attempt(sign_job(releasing(delay=30, tries=3)))

    assert retry.value.countdown == 30
    assert retry.value.error is None
    assert jobs.failures == []
    assert not FailedJob.objects.exists()


def test_a_release_counts_as_an_attempt_like_laravel() -> None:
    with pytest.raises(MaxAttemptsExceeded) as error:
        run_attempt(sign_job(releasing(tries=3)), attempt=3)

    assert str(error.value) == (
        "tests.testapp.jobs:ReleasingJob has been attempted too many times."
    )
    assert failed_with() == [MaxAttemptsExceeded]
    assert "MaxAttemptsExceeded" in FailedJob.objects.get().exception


def test_with_the_workers_default_of_one_try_a_release_fails_the_job() -> None:
    with pytest.raises(MaxAttemptsExceeded):
        run_attempt(sign_job(releasing(tries=None)), default_tries=1)


def test_tries_zero_releases_forever() -> None:
    with pytest.raises(RetryRequested):
        run_attempt(sign_job(releasing(tries=0)), attempt=10_000)


def test_a_release_past_the_deadline_fails_the_job() -> None:
    deadline = timezone.now() + datetime.timedelta(seconds=10)

    with pytest.raises(JobDeadlinePassed):
        run_attempt(sign_job(releasing(delay=60), retry_until=deadline))

    assert failed_with() == [JobDeadlinePassed]


def test_a_release_before_the_deadline_ignores_tries() -> None:
    deadline = timezone.now() + datetime.timedelta(hours=1)

    with pytest.raises(RetryRequested):
        run_attempt(sign_job(releasing(delay=60, tries=1), retry_until=deadline), attempt=5)


def test_a_release_carries_the_exception_count_unchanged() -> None:
    with pytest.raises(RetryRequested) as retry:
        run_attempt(sign_job(releasing(tries=0)), exceptions=3)

    assert retry.value.exceptions == 3


# --- max_exceptions counts exceptions, not attempts ---------------------------------------


def test_each_exception_is_counted_for_the_next_attempt() -> None:
    with pytest.raises(RetryRequested) as retry:
        run_attempt(sign_job(FlakyJob(failures=99)), attempt=2, exceptions=1)

    assert retry.value.exceptions == 2


def test_max_exceptions_ignores_released_attempts() -> None:
    job = FlakyJob(failures=99)
    job.tries, job.max_exceptions = 0, 2

    # Attempt 9, but only 0 earlier exceptions (the rest were releases): retry.
    with pytest.raises(RetryRequested):
        run_attempt(sign_job(job), attempt=9, exceptions=0)
    # One earlier exception: this one is the second, so the job fails.
    with pytest.raises(JobFailedError):
        run_attempt(sign_job(job), attempt=10, exceptions=1)

    assert failed_with() == [JobFailedError]


@pytest.mark.parametrize("exceptions", [-1, True, "2", 1.5, None])
def test_an_invalid_exception_count_is_rejected_and_recorded(exceptions: object) -> None:
    with pytest.raises(InvalidPayload, match="exception count"):
        execution.run(
            sign_job(RecordJob("never")),
            origin=ORIGIN,
            exceptions=exceptions,
            allow_retry=True,
        )

    assert jobs.handled == []
    assert FailedJob.objects.count() == 1


# --- Sync: nowhere to release to ---------------------------------------------------------


def test_a_sync_job_cant_be_released() -> None:
    with pytest.raises(JobReleased, match="ReleasingJob was released, but it runs synchronously"):
        PendingDispatch(releasing()).dispatch_sync()

    assert jobs.failures == []
    assert not FailedJob.objects.exists()


# --- Job.release() -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("delay", "seconds"),
    [(0, 0), (15, 15), (2.5, 2.5), (datetime.timedelta(minutes=2), 120)],
)
def test_release_accepts_seconds_or_a_timedelta(
    delay: float | datetime.timedelta, seconds: float
) -> None:
    with pytest.raises(ReleaseRequested) as release:
        RecordJob("x").release(delay)

    assert release.value.delay == seconds


@pytest.mark.parametrize(
    ("delay", "error"),
    [(-1, ValueError), (float("inf"), ValueError), ("5", TypeError), (True, TypeError)],
)
def test_release_rejects_invalid_delays(delay: object, error: type[Exception]) -> None:
    with pytest.raises(error):
        RecordJob("x").release(delay)  # type: ignore[arg-type]  # invalid on purpose

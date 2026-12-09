"""``WithoutOverlapping``: one job per key at a time, through a cache lock."""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from django.core.cache import cache

from fiction_kit.queue import Job, execution
from fiction_kit.queue.celery_config import HARD_TIME_LIMIT_GRACE
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.jobs import ReleaseRequested
from fiction_kit.queue.middleware import WithoutOverlapping
from fiction_kit.queue.payload import sign_job
from tests.testapp import jobs
from tests.testapp.jobs import JobFailedError, OtherOverlapJob, OverlapJob

pytestmark = pytest.mark.usefixtures("job_log")


@pytest.fixture(autouse=True)
def clean_cache() -> Iterator[None]:
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def lock_timeouts(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """The expiry each lock was taken with, recorded at the cache boundary."""
    timeouts: list[object] = []
    add = cache.add

    def recording_add(key: str, value: Any, timeout: Any = None, **kwargs: Any) -> bool:
        timeouts.append(timeout)
        return add(key, value, timeout, **kwargs)

    monkeypatch.setattr(cache, "add", recording_add)
    return timeouts


def run(job: OverlapJob, next_: Callable[[Job], None] | None = None) -> None:
    """Run ``job`` through its lock, with ``next_`` standing in for the rest of the pipeline."""
    (lock,) = job.middleware()
    lock.handle(job, next_ or (lambda j: j.handle()))


def while_running(action: Callable[[], None]) -> Callable[[Job], None]:
    """A pipeline that does ``action`` while the job holds its lock, then runs the job."""

    def next_(job: Job) -> None:
        action()
        job.handle()

    return next_


def test_a_free_lock_runs_the_job_and_is_freed_afterwards() -> None:
    run(OverlapJob("first", "report-7"))
    run(OverlapJob("second", "report-7"))

    assert jobs.handled == [("overlap", "first"), ("overlap", "second")]


def test_a_held_lock_releases_the_job_at_once_by_default() -> None:
    def overlap() -> None:
        with pytest.raises(ReleaseRequested) as release:
            run(OverlapJob("blocked", "report-7"))
        assert release.value.delay == 0

    run(OverlapJob("holder", "report-7"), while_running(overlap))

    assert jobs.handled == [("overlap", "holder")]


def test_release_after_sets_the_delay() -> None:
    def overlap() -> None:
        with pytest.raises(ReleaseRequested) as release:
            run(OverlapJob("blocked", "report-7", release_after=30))
        assert release.value.delay == 30

    run(OverlapJob("holder", "report-7"), while_running(overlap))


def test_dont_release_drops_the_overlapping_job() -> None:
    def overlap() -> None:
        run(OverlapJob("dropped", "report-7", dont_release=True))

    run(OverlapJob("holder", "report-7"), while_running(overlap))

    assert jobs.handled == [("overlap", "holder")]


def test_different_keys_dont_block_each_other() -> None:
    run(OverlapJob("a", "report-1"), while_running(lambda: run(OverlapJob("b", "report-2"))))

    assert sorted(jobs.handled) == [("overlap", "a"), ("overlap", "b")]


def test_the_lock_is_per_job_class_unless_shared() -> None:
    run(OverlapJob("a", "k"), while_running(lambda: run(OtherOverlapJob("b", "k"))))
    assert sorted(jobs.handled) == [("overlap", "a"), ("overlap", "b")]

    def shared_overlap() -> None:
        with pytest.raises(ReleaseRequested):
            run(OtherOverlapJob("blocked", "k", shared=True))

    run(OverlapJob("holder", "k", shared=True), while_running(shared_overlap))


def test_the_lock_is_freed_when_the_job_raises() -> None:
    def explode(job: Job) -> None:
        raise JobFailedError("boom")

    with pytest.raises(JobFailedError):
        run(OverlapJob("x", "report-7"), explode)

    run(OverlapJob("after", "report-7"))
    assert jobs.handled == [("overlap", "after")]


def test_a_lock_taken_over_by_another_worker_is_left_alone() -> None:
    def expire_and_steal() -> None:
        # The lock expired mid-run and another worker took it: we must not free theirs.
        cache.clear()
        run(OverlapJob("thief", "report-7"), while_running(steal_blocked))

    def steal_blocked() -> None:
        with pytest.raises(ReleaseRequested):
            run(OverlapJob("third", "report-7"))

    run(OverlapJob("holder", "report-7"), while_running(expire_and_steal))

    assert jobs.handled == [("overlap", "thief"), ("overlap", "holder")]


def test_the_lock_expires_with_the_attempts_time_limit(lock_timeouts: list[object]) -> None:
    job = OverlapJob("x", "report-7")  # timeout = 30

    execution.run(sign_job(job), origin=Origin("redis", "default"), allow_retry=True)

    assert lock_timeouts == [30 + HARD_TIME_LIMIT_GRACE]


def test_without_a_job_timeout_the_workers_timeout_applies(lock_timeouts: list[object]) -> None:
    job = OverlapJob("x", "report-7")
    job.timeout = None

    execution.run(
        sign_job(job), origin=Origin("redis", "default"), allow_retry=True, default_timeout=90
    )

    assert lock_timeouts == [90 + HARD_TIME_LIMIT_GRACE]


def test_with_no_time_limit_at_all_the_lock_never_expires(lock_timeouts: list[object]) -> None:
    job = OverlapJob("x", "report-7")
    job.timeout = None

    execution.run(sign_job(job), origin=Origin("redis", "default"), allow_retry=True)

    assert lock_timeouts == [None]


def test_expire_after_overrides_the_time_limit(lock_timeouts: list[object]) -> None:
    run(OverlapJob("x", "report-7", expire_after=600))

    assert lock_timeouts == [600]


@pytest.mark.parametrize(
    ("build", "error", "message"),
    [
        (lambda: WithoutOverlapping(1.5), TypeError, "key must be a str or int"),  # type: ignore[arg-type]  # invalid on purpose
        (lambda: WithoutOverlapping().release_after(-1), ValueError, "at least 0"),
        (lambda: WithoutOverlapping().expire_after(0), ValueError, "at least 1"),
        (lambda: WithoutOverlapping().release_after("5"), TypeError, "must be an int"),  # type: ignore[arg-type]  # invalid on purpose
    ],
)
def test_invalid_options_are_rejected(
    build: Callable[[], object], error: type[Exception], message: str
) -> None:
    with pytest.raises(error, match=message):
        build()

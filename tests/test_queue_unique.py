"""``ShouldBeUnique`` and ``ShouldBeUniqueUntilProcessing``: one queued job per unique id."""

import logging
from collections.abc import Iterator
from typing import Any

import pytest
from django.core.cache import cache
from django.db import transaction
from django.test import override_settings
from kombu.exceptions import OperationalError

from fiction_kit.queue import PendingDispatch, ShouldBeUnique, execution
from fiction_kit.queue.execution import JobReleased, RetryRequested
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.jobs import Job
from fiction_kit.queue.payload import unsign_job
from tests.conftest import RECORDING_BROKER_URL, RecordingApp
from tests.testapp import jobs
from tests.testapp.jobs import (
    BadUniqueIdJob,
    JobFailedError,
    OtherUniqueJob,
    ProcessingUniqueJob,
    RecordJob,
    TimedUniqueJob,
    UniqueJob,
)

pytestmark = [
    pytest.mark.usefixtures("job_log", "clean_cache"),
    # Dispatching outside a transaction sends at once; tests open their own transactions.
    pytest.mark.django_db(transaction=True),
]

ORIGIN = Origin("redis", "default")
QUEUES = {
    "default": "redis",
    "connections": {
        "redis": {"driver": "redis", "url": RECORDING_BROKER_URL},
        "local": {"driver": "sync"},
    },
}


@pytest.fixture(autouse=True)
def queue_config() -> Iterator[None]:
    with override_settings(FICTION={"queue": QUEUES}):
        yield


@pytest.fixture
def clean_cache() -> Iterator[None]:
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def lock_timeouts(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    timeouts: list[object] = []
    add = cache.add

    def recording_add(key: str, value: Any, timeout: Any = None, **kwargs: Any) -> bool:
        timeouts.append(timeout)
        return add(key, value, timeout, **kwargs)

    monkeypatch.setattr(cache, "add", recording_add)
    return timeouts


def sent_ids(app: RecordingApp) -> list[int]:
    ids = []
    for sent in app.sent:
        job = unsign_job(sent.args[0]).job
        assert isinstance(job, UniqueJob | ProcessingUniqueJob)
        ids.append(job.report_id)
    return ids


def run_sent(app: RecordingApp, index: int = 0, **options: Any) -> None:
    """Run what the app was sent, as a worker would."""
    execution.run(app.sent[index].args[0], origin=ORIGIN, allow_retry=True, **options)


# --- Dispatching -------------------------------------------------------------------------


def test_dispatch_reports_whether_a_job_was_sent(recording_app: RecordingApp) -> None:
    assert RecordJob("a").dispatch() is True
    assert RecordJob("a").dispatch() is True
    assert len(recording_app.sent) == 2


def test_a_duplicate_unique_job_isnt_sent(recording_app: RecordingApp) -> None:
    assert UniqueJob(7).dispatch() is True
    assert UniqueJob(7).dispatch() is False

    assert sent_ids(recording_app) == [7]


def test_unique_ids_and_classes_are_separate(recording_app: RecordingApp) -> None:
    assert UniqueJob(7).dispatch() is True
    assert UniqueJob(8).dispatch() is True
    assert OtherUniqueJob(7).dispatch() is True

    assert sent_ids(recording_app) == [7, 8, 7]


def test_unique_id_defaults_to_empty_so_the_class_itself_is_unique() -> None:
    # Like Laravel's uniqueId(): without an override, every instance shares one lock.
    assert ShouldBeUnique.unique_id(UniqueJob(1)) == ""


def test_dispatch_if_and_unless_report_too(recording_app: RecordingApp) -> None:
    assert UniqueJob(7).dispatch_if(True) is True
    assert UniqueJob(7).dispatch_if(True) is False
    assert UniqueJob(8).dispatch_if(False) is False
    assert UniqueJob(8).dispatch_unless(False) is True
    assert UniqueJob(9).dispatch_unless(True) is False


def test_unique_for_sets_the_locks_expiry(
    recording_app: RecordingApp, lock_timeouts: list[object]
) -> None:
    TimedUniqueJob(1).dispatch()
    UniqueJob(1).dispatch()

    # 0 (the default) means the lock never expires, like Laravel.
    assert lock_timeouts == [3600, None]


def test_after_commit_takes_the_lock_when_the_job_is_sent(
    recording_app: RecordingApp, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="fiction_kit.queue"), transaction.atomic():
        # Inside the transaction nothing is sent yet, so neither can know.
        assert UniqueJob(7).dispatch() is True
        assert UniqueJob(7).dispatch() is True
        assert recording_app.sent == []

    assert sent_ids(recording_app) == [7]
    assert caplog.messages == [
        "Skipped tests.testapp.jobs:UniqueJob: an identical unique job is already queued."
    ]


def test_a_rollback_leaves_no_lock(recording_app: RecordingApp) -> None:
    with pytest.raises(RuntimeError), transaction.atomic():
        UniqueJob(7).dispatch()
        raise RuntimeError("roll back")

    assert UniqueJob(7).dispatch() is True
    assert sent_ids(recording_app) == [7]


def test_before_commit_knows_at_once(recording_app: RecordingApp) -> None:
    with transaction.atomic():
        assert UniqueJob(7).before_commit().dispatch() is True
        assert UniqueJob(7).before_commit().dispatch() is False


def test_a_failed_send_frees_the_lock(
    recording_app: RecordingApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = {"down": True}
    send_task = recording_app.send_task

    def flaky_send(*args: Any, **kwargs: Any) -> Any:
        if broker["down"]:
            raise OperationalError("connection refused")
        return send_task(*args, **kwargs)

    monkeypatch.setattr(recording_app, "send_task", flaky_send)
    with pytest.raises(OperationalError):
        UniqueJob(7).dispatch()
    broker["down"] = False

    assert UniqueJob(7).dispatch() is True


def test_dispatch_sync_ignores_uniqueness_like_laravel(recording_app: RecordingApp) -> None:
    UniqueJob(7).dispatch()

    PendingDispatch(UniqueJob(7)).dispatch_sync()

    assert jobs.handled == [("unique", 7)]


def test_a_unique_job_on_the_sync_connection_runs_and_frees_its_lock() -> None:
    assert UniqueJob(7).on_connection("local").dispatch() is True
    assert UniqueJob(7).on_connection("local").dispatch() is True

    assert jobs.handled == [("unique", 7), ("unique", 7)]


def test_a_released_sync_job_frees_its_lock() -> None:
    with pytest.raises(JobReleased):
        UniqueJob(7, release=True).on_connection("local").dispatch()

    with pytest.raises(JobReleased):
        UniqueJob(7, release=True).on_connection("local").dispatch()


def test_unique_id_must_be_a_str_or_int(recording_app: RecordingApp) -> None:
    with pytest.raises(TypeError, match=r"BadUniqueIdJob\.unique_id\(\) must return a str or int"):
        BadUniqueIdJob().dispatch()

    assert recording_app.sent == []


@pytest.mark.parametrize(("value", "error"), [(-1, ValueError), ("1h", TypeError)])
def test_unique_for_is_checked_when_the_class_is_defined(
    value: object, error: type[Exception]
) -> None:
    with pytest.raises(error, match="unique_for"):

        class Broken(ShouldBeUnique, Job):
            unique_for = value  # type: ignore[assignment]  # invalid on purpose

            def handle(self) -> None: ...


# --- The worker frees the lock -----------------------------------------------------------


def test_a_finished_job_frees_its_lock(recording_app: RecordingApp) -> None:
    UniqueJob(7).dispatch()

    run_sent(recording_app)

    assert UniqueJob(7).dispatch() is True


def test_a_job_that_fails_for_good_frees_its_lock(recording_app: RecordingApp) -> None:
    UniqueJob(7, fail=True).dispatch()

    with pytest.raises(JobFailedError):
        run_sent(recording_app)

    assert UniqueJob(7).dispatch() is True


def test_a_job_that_will_retry_keeps_its_lock(recording_app: RecordingApp) -> None:
    job = UniqueJob(7, fail=True)
    job.tries = 3
    job.dispatch()

    with pytest.raises(RetryRequested):
        run_sent(recording_app)

    assert UniqueJob(7).dispatch() is False


def test_a_released_job_keeps_its_lock(recording_app: RecordingApp) -> None:
    job = UniqueJob(7, release=True)
    job.tries = 3
    job.dispatch()

    with pytest.raises(RetryRequested):
        run_sent(recording_app)

    assert UniqueJob(7).dispatch() is False


def test_a_job_skipped_by_middleware_frees_its_lock(
    recording_app: RecordingApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    UniqueJob(7).dispatch()
    monkeypatch.setattr(UniqueJob, "middleware", lambda job: [jobs.Gate()])

    run_sent(recording_app)

    assert UniqueJob(7).dispatch() is True


def test_a_lock_taken_over_after_expiring_is_left_alone(recording_app: RecordingApp) -> None:
    UniqueJob(7).dispatch()
    cache.clear()  # the lock expired...
    assert UniqueJob(7).dispatch() is True  # ...and a new job took it

    run_sent(recording_app, 0)  # the old job finishing must not free the new job's lock

    assert UniqueJob(7).dispatch() is False


def test_until_processing_frees_the_lock_before_handle(recording_app: RecordingApp) -> None:
    ProcessingUniqueJob(7).dispatch()

    run_sent(recording_app)

    # handle() could dispatch its successor: the lock was already free.
    assert jobs.handled == [("successor sent", True)]
    assert sent_ids(recording_app) == [7, 7]

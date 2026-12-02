from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import pytest
from django.db import transaction
from django.test import override_settings

from tests.conftest import RECORDING_BROKER_URL, RecordingApp
from tests.testapp import jobs
from tests.testapp.jobs import RecordJob

pytestmark = pytest.mark.usefixtures("job_log")

type CaptureOnCommit = Callable[..., AbstractContextManager[list[Callable[[], Any]]]]

broker_settings = override_settings(
    FICTION={
        "queue": {
            "default": "redis",
            "connections": {
                "redis": {"driver": "redis", "url": RECORDING_BROKER_URL},
                "inline": {"driver": "sync"},
            },
        }
    }
)


class RolledBack(Exception):
    """Raised inside an atomic block to roll it back."""


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_a_job_is_sent_only_once_the_transaction_commits(recording_app: RecordingApp) -> None:
    with transaction.atomic():
        RecordJob("x").dispatch()
        assert recording_app.sent == []

    assert len(recording_app.sent) == 1


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_a_rolled_back_transaction_never_sends_the_job(recording_app: RecordingApp) -> None:
    with pytest.raises(RolledBack), transaction.atomic():
        RecordJob("x").dispatch()
        raise RolledBack

    assert recording_app.sent == []


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_a_rolled_back_savepoint_drops_only_its_own_jobs(recording_app: RecordingApp) -> None:
    with transaction.atomic():
        RecordJob("outer").dispatch()
        with pytest.raises(RolledBack), transaction.atomic():
            RecordJob("inner").dispatch()
            raise RolledBack

    (sent,) = recording_app.sent
    assert "outer" in str(sent.args)


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_outside_a_transaction_the_job_is_sent_immediately(recording_app: RecordingApp) -> None:
    RecordJob("x").dispatch()

    assert len(recording_app.sent) == 1


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_before_commit_sends_immediately_inside_a_transaction(
    recording_app: RecordingApp,
) -> None:
    with pytest.raises(RolledBack), transaction.atomic():
        RecordJob("x").before_commit().dispatch()
        assert len(recording_app.sent) == 1
        raise RolledBack


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_a_class_can_opt_out_of_after_commit(recording_app: RecordingApp) -> None:
    job = RecordJob("x")
    job.after_commit = False

    with transaction.atomic():
        job.dispatch()
        assert len(recording_app.sent) == 1


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_the_sync_connection_also_waits_for_the_commit(recording_app: RecordingApp) -> None:
    with transaction.atomic():
        RecordJob("x").on_connection("inline").dispatch()
        assert jobs.handled == []

    assert jobs.handled == [("record", "x")]


@pytest.mark.django_db(transaction=True)
def test_dispatch_sync_always_runs_immediately() -> None:
    with pytest.raises(RolledBack), transaction.atomic():
        RecordJob("x").dispatch_sync()
        assert jobs.handled == [("record", "x")]
        raise RolledBack


@broker_settings
def test_errors_are_raised_at_dispatch_not_at_commit(
    recording_app: RecordingApp, django_capture_on_commit_callbacks: CaptureOnCommit, db: None
) -> None:
    job = RecordJob("x")
    job.value = b"bytes"  # type: ignore[assignment]  # the error under test

    with django_capture_on_commit_callbacks() as callbacks, pytest.raises(TypeError):
        job.dispatch()

    assert callbacks == []


@broker_settings
def test_an_unknown_connection_is_rejected_at_dispatch(
    recording_app: RecordingApp, django_capture_on_commit_callbacks: CaptureOnCommit, db: None
) -> None:
    with (
        django_capture_on_commit_callbacks() as callbacks,
        pytest.raises(ValueError, match="Unknown queue connection"),
    ):
        RecordJob("x").on_connection("nope").dispatch()

    assert callbacks == []


@broker_settings
def test_the_job_is_captured_at_dispatch_time(
    recording_app: RecordingApp, django_capture_on_commit_callbacks: CaptureOnCommit, db: None
) -> None:
    job = RecordJob("before")

    with django_capture_on_commit_callbacks(execute=True):
        job.dispatch()
        job.value = "changed after dispatch"

    (sent,) = recording_app.sent
    assert "before" in str(sent.args)
    assert "changed" not in str(sent.args)


class BrokerDown(Exception):
    """Stands in for a broker connection error."""


@broker_settings
@pytest.mark.django_db(transaction=True)
def test_a_send_failure_after_commit_is_raised(
    recording_app: RecordingApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise BrokerDown

    monkeypatch.setattr(recording_app, "send_task", fail)

    with pytest.raises(BrokerDown), transaction.atomic():
        RecordJob("x").dispatch()

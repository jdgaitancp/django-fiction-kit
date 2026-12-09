import datetime
import math

import pytest
from django.test import override_settings
from django.utils import timezone

from fiction_kit.queue import Job, PendingDispatch
from fiction_kit.queue.payload import PAYLOAD_PURPOSE, sign_job, unsign_job
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME
from fiction_kit.signing import unsign
from tests.conftest import RECORDING_BROKER_URL, RecordingApp
from tests.testapp import jobs
from tests.testapp.jobs import DeadlineJob, FailingJob, JobFailedError, RecordJob, ReportJob

# No wrapping test transaction: these jobs dispatch outside a transaction, so after_commit
# sends them at once (test_queue_after_commit.py covers transactions).
pytestmark = [pytest.mark.usefixtures("job_log"), pytest.mark.django_db(transaction=True)]

RECORD_JOB_PATH = "tests.testapp.jobs:RecordJob"
BROKER_QUEUE = {
    "queue": {
        "default": "redis",
        "connections": {
            "redis": {"driver": "redis", "url": RECORDING_BROKER_URL, "queue": "default"},
            "inline": {"driver": "sync"},
        },
    }
}
broker_settings = override_settings(FICTION=BROKER_QUEUE)


def sent_job(app: RecordingApp) -> Job:
    (sent,) = app.sent
    (token,) = sent.args
    return unsign_job(token).job


@broker_settings
def test_dispatch_sends_the_job_to_the_default_connection(recording_app: RecordingApp) -> None:
    RecordJob("x").dispatch()

    (sent,) = recording_app.sent
    assert sent.name == RUN_JOB_TASK_NAME
    assert sent.queue == "default"
    assert sent.countdown is None and sent.eta is None
    # Flower and Celery events show the job class instead of fiction_kit.run_job.
    assert sent.shadow == RECORD_JOB_PATH
    restored = sent_job(recording_app)
    assert isinstance(restored, RecordJob) and restored.value == "x"
    assert jobs.handled == []


@broker_settings
def test_on_queue_sets_the_queue_and_travels_with_the_job(recording_app: RecordingApp) -> None:
    RecordJob("x").on_queue("audio").dispatch()

    assert recording_app.sent[0].queue == "audio"
    assert sent_job(recording_app).queue == "audio"


@broker_settings
def test_a_queue_set_on_the_class_is_used(recording_app: RecordingApp) -> None:
    ReportJob("x").dispatch()

    assert recording_app.sent[0].queue == "reports"


@broker_settings
def test_on_connection_picks_another_connection(recording_app: RecordingApp) -> None:
    RecordJob("now").on_connection("inline").dispatch()

    assert recording_app.sent == []
    assert jobs.handled == [("record", "now")]


@broker_settings
def test_an_unknown_connection_is_rejected_before_sending(recording_app: RecordingApp) -> None:
    with pytest.raises(ValueError, match="Unknown queue connection 'redsi'"):
        RecordJob("x").on_connection("redsi").dispatch()

    assert recording_app.sent == []


@broker_settings
@pytest.mark.parametrize(
    ("delay", "countdown"),
    [(0, 0), (30, 30), (2.5, 2.5), (datetime.timedelta(minutes=2), 120.0)],
)
def test_relative_delays_become_a_countdown(
    recording_app: RecordingApp, delay: float | datetime.timedelta, countdown: float
) -> None:
    RecordJob("x").delay(delay).dispatch()

    (sent,) = recording_app.sent
    assert (sent.countdown, sent.eta) == (countdown, None)


@broker_settings
def test_a_datetime_delay_becomes_an_eta(recording_app: RecordingApp) -> None:
    when = timezone.now() + datetime.timedelta(hours=1)

    RecordJob("x").delay(when).dispatch()

    (sent,) = recording_app.sent
    assert (sent.countdown, sent.eta) == (None, when)


@pytest.mark.parametrize(
    ("delay", "error"),
    [
        (-1, ValueError),
        (-0.5, ValueError),
        (datetime.timedelta(seconds=-1), ValueError),
        (math.inf, ValueError),
        (math.nan, ValueError),
        (True, TypeError),
        ("60", TypeError),
        (None, TypeError),
        (datetime.datetime(2030, 1, 1), ValueError),  # noqa: DTZ001  # the naive datetime under test
    ],
)
def test_invalid_delays_are_rejected(delay: object, error: type[Exception]) -> None:
    with pytest.raises(error, match="delay"):
        RecordJob("x").delay(delay)  # type: ignore[arg-type]  # the error under test


@override_settings(USE_TZ=False, FICTION=BROKER_QUEUE)
def test_naive_datetimes_are_allowed_without_use_tz(recording_app: RecordingApp) -> None:
    when = datetime.datetime(2030, 1, 1, 12, 0)  # noqa: DTZ001  # USE_TZ=False projects are naive

    RecordJob("x").delay(when).dispatch()

    # Naive means the project's TIME_ZONE; Celery gets an aware datetime.
    assert recording_app.sent[0].eta == timezone.make_aware(when)


def test_the_sync_connection_ignores_the_delay_like_laravel() -> None:
    RecordJob("now").delay(3600).dispatch()

    assert jobs.handled == [("record", "now")]


@broker_settings
def test_options_set_on_the_instance_are_checked_at_dispatch(recording_app: RecordingApp) -> None:
    job = RecordJob("x")
    job.tries = -1

    with pytest.raises(ValueError, match=r"RecordJob\.tries"):
        job.dispatch()

    assert recording_app.sent == []


@broker_settings
def test_on_queue_rejects_an_empty_name_at_dispatch(recording_app: RecordingApp) -> None:
    with pytest.raises(ValueError, match=r"RecordJob\.queue"):
        RecordJob("x").on_queue("").dispatch()


@broker_settings
def test_dispatch_sync_runs_now_even_with_a_broker_default(recording_app: RecordingApp) -> None:
    RecordJob("now").dispatch_sync()

    assert recording_app.sent == []
    assert jobs.handled == [("record", "now")]


def test_dispatch_sync_applies_the_same_payload_rules_as_a_worker() -> None:
    job = RecordJob("x")
    job.value = b"bytes"  # type: ignore[assignment]  # the error under test

    with pytest.raises(TypeError):
        job.dispatch_sync()

    assert jobs.handled == []


def test_dispatch_sync_reports_failures_like_a_worker() -> None:
    with pytest.raises(JobFailedError):
        FailingJob().dispatch_sync()

    assert [name for name, _ in jobs.failures] == ["failed"]


@broker_settings
@pytest.mark.parametrize(("condition", "sent"), [(True, 1), (False, 0)])
def test_dispatch_if(recording_app: RecordingApp, condition: bool, sent: int) -> None:
    RecordJob("x").dispatch_if(condition)

    assert len(recording_app.sent) == sent


@broker_settings
@pytest.mark.parametrize(("condition", "sent"), [(True, 0), (False, 1)])
def test_dispatch_unless(recording_app: RecordingApp, condition: bool, sent: int) -> None:
    RecordJob("x").dispatch_unless(condition)

    assert len(recording_app.sent) == sent


@broker_settings
def test_options_chain_in_any_order(recording_app: RecordingApp) -> None:
    pending = RecordJob("x").delay(5).on_queue("audio").on_connection("redis")

    assert isinstance(pending, PendingDispatch)
    pending.dispatch_if(True)

    (sent,) = recording_app.sent
    assert (sent.queue, sent.countdown) == ("audio", 5)


def test_after_commit_and_before_commit_set_the_jobs_option() -> None:
    job = RecordJob("x")

    job.before_commit()
    assert job.after_commit is False
    job.on_queue("q").after_commit()
    assert job.after_commit is True
    job.on_queue("q").before_commit()
    assert job.after_commit is False


@pytest.mark.parametrize("name", ["dispatch", "delay", "on_queue", "handle", "failed"])
def test_attributes_that_hide_job_methods_are_rejected(name: str) -> None:
    job = RecordJob("x")
    setattr(job, name, "oops")

    with pytest.raises(TypeError, match=rf"RecordJob\.{name} hides"):
        job.dispatch_sync()


def test_payload_never_contains_dispatch_only_state() -> None:
    job = RecordJob("x")
    job.delay(60)

    payload = unsign(sign_job(job), purpose=PAYLOAD_PURPOSE)

    assert payload == {
        "job": RECORD_JOB_PATH,
        "data": {"value": "x"},
        "retry_until": None,
        "unique_lock": None,
    }


@broker_settings
def test_retry_until_is_evaluated_at_dispatch_and_signed_with_the_job(
    recording_app: RecordingApp,
) -> None:
    deadline = timezone.now() + datetime.timedelta(minutes=10)

    DeadlineJob("x", deadline).dispatch()

    (token,) = recording_app.sent[0].args
    assert unsign_job(token).retry_until == deadline


@pytest.mark.parametrize(
    ("deadline", "error"),
    [
        (datetime.datetime(2030, 1, 1), ValueError),  # noqa: DTZ001  # the naive datetime under test
        ("tomorrow", TypeError),
        (datetime.date(2030, 1, 1), TypeError),
    ],
)
def test_an_invalid_retry_until_fails_at_dispatch(deadline: object, error: type[Exception]) -> None:
    with pytest.raises(error, match="retry_until"):
        DeadlineJob("x", deadline).dispatch()  # type: ignore[arg-type]  # the error under test


@broker_settings
def test_timeout_becomes_a_soft_limit_with_a_hard_limit_behind_it(
    recording_app: RecordingApp,
) -> None:
    job = RecordJob("x")
    job.timeout = 30

    job.dispatch()

    (sent,) = recording_app.sent
    assert (sent.soft_time_limit, sent.time_limit) == (30, 35)


@broker_settings
def test_no_timeout_leaves_the_workers_limits_alone(recording_app: RecordingApp) -> None:
    RecordJob("x").dispatch()

    (sent,) = recording_app.sent
    assert (sent.soft_time_limit, sent.time_limit) == (None, None)

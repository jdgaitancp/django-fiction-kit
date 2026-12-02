from collections.abc import Iterator

import pytest
from celery import Celery

from fiction_kit import signing
from fiction_kit.queue.celery_config import JSON_ONLY
from fiction_kit.queue.tasks import PAYLOAD_PURPOSE, RUN_JOB_TASK_NAME, decode_payload, run_job
from fiction_kit.signing import InvalidSignature

FORGED_TOKEN = '{"job": "x"}:forged'


@pytest.fixture
def eager_app() -> Iterator[Celery]:
    """A throwaway Celery app running tasks in-process, like a project's own app would."""
    app = Celery("fiction-kit-tests", set_as_current=False)
    app.conf.update(JSON_ONLY, task_always_eager=True, task_eager_propagates=True)
    yield app
    app.close()


def test_decode_payload_returns_a_signed_queue_payload() -> None:
    token = signing.sign({"job": "x"}, purpose=PAYLOAD_PURPOSE)

    assert decode_payload(token) == {"job": "x"}


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("", id="empty"),
        pytest.param('{"job": "x"}', id="unsigned"),
        pytest.param(FORGED_TOKEN, id="forged"),
    ],
)
def test_decode_payload_rejects_unsigned_or_forged_tokens(token: str) -> None:
    with pytest.raises(InvalidSignature):
        decode_payload(token)


def test_decode_payload_rejects_a_tampered_payload() -> None:
    token = signing.sign({"job": "x"}, purpose=PAYLOAD_PURPOSE)

    with pytest.raises(InvalidSignature):
        decode_payload(token.replace('"x"', '"y"'))


def test_decode_payload_rejects_payloads_signed_for_another_purpose() -> None:
    token = signing.sign({"job": "x"}, purpose="mail")

    with pytest.raises(InvalidSignature):
        decode_payload(token)


@pytest.mark.parametrize("token", [None, b"bytes", {"job": "x"}, 1])
def test_decode_payload_rejects_non_string_tokens(token: object) -> None:
    with pytest.raises(TypeError, match="signed string"):
        decode_payload(token)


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


def test_run_job_runs_through_a_project_celery_app(eager_app: Celery) -> None:
    token = signing.sign({"job": "x"}, purpose=PAYLOAD_PURPOSE)
    # shared_task attaches to every app, so the project's own app finds it by name.
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    result = task.apply_async(args=(token,))

    # Nothing from the payload is returned, so the result backend never stores it.
    assert result.get() is None


def test_run_job_rejects_a_forged_token_through_a_project_celery_app(eager_app: Celery) -> None:
    task = eager_app.tasks[RUN_JOB_TASK_NAME]

    with pytest.raises(InvalidSignature):
        task.apply_async(args=(FORGED_TOKEN,))

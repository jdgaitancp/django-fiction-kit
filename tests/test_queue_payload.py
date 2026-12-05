import datetime

import pytest
from django.utils import timezone

from fiction_kit import signing
from fiction_kit.queue import Job
from fiction_kit.queue.payload import (
    PAYLOAD_PURPOSE,
    QueuedJob,
    UniqueLock,
    peek_job_class,
    sign_job,
    unsign_job,
)
from fiction_kit.serialization import InvalidPayload, ModelNotFound
from fiction_kit.signing import InvalidSignature
from tests.testapp import jobs
from tests.testapp.jobs import SendWelcome
from tests.testapp.models import Author

FORGED_TOKEN = '{"job": "tests.testapp.jobs:SendWelcome", "data": {}, "retry_until": null}:forged'
SEND_WELCOME = "tests.testapp.jobs:SendWelcome"

pytestmark = pytest.mark.usefixtures("job_log")


@pytest.fixture
def author(db: None) -> Author:
    return Author.objects.create(name="Ada", email="ada@example.com")


def signed(value: object) -> str:
    return signing.sign(value, purpose=PAYLOAD_PURPOSE)


def test_a_job_round_trips_without_rerunning_init(author: Author) -> None:
    job = SendWelcome(author, greeting="Hi")

    restored = unsign_job(sign_job(job)).job

    assert type(restored) is SendWelcome
    assert isinstance(restored, SendWelcome)
    assert restored.greeting == "Hi"
    assert restored.author == author
    assert jobs.handled == [("init", "Hi")]


def test_models_are_refetched_not_copied(author: Author) -> None:
    token = sign_job(SendWelcome(author))
    Author.objects.filter(pk=author.pk).update(name="Ada Lovelace")

    restored = unsign_job(token).job

    assert isinstance(restored, SendWelcome)
    assert restored.author is not author
    assert restored.author.name == "Ada Lovelace"


def test_payload_holds_the_class_path_attributes_deadline_and_lock_only(author: Author) -> None:
    payload = signing.unsign(sign_job(SendWelcome(author)), purpose=PAYLOAD_PURPOSE)

    assert payload == {
        "job": SEND_WELCOME,
        "data": {"author": author, "greeting": "Hello"},
        "retry_until": None,
        "unique_lock": None,
    }


def test_the_unique_lock_travels_signed_with_the_job(author: Author) -> None:
    lock = UniqueLock(key="fiction:unique:abc", owner="owner-token")

    queued = unsign_job(sign_job(SendWelcome(author), unique_lock=lock))

    assert queued.unique_lock == lock


def test_the_retry_deadline_travels_with_the_job(author: Author) -> None:
    deadline = timezone.now() + datetime.timedelta(minutes=10)

    queued = unsign_job(sign_job(SendWelcome(author), retry_until=deadline))

    assert queued == QueuedJob(job=queued.job, retry_until=deadline)
    assert isinstance(queued.job, SendWelcome)


def test_no_deadline_round_trips_as_none(author: Author) -> None:
    assert unsign_job(sign_job(SendWelcome(author))).retry_until is None


def test_payload_stores_a_model_reference_not_its_fields(author: Author) -> None:
    payload_json = sign_job(SendWelcome(author)).rpartition(":")[0]

    assert "ada@example.com" not in payload_json


def test_instance_overrides_of_options_survive_the_round_trip(author: Author) -> None:
    job = SendWelcome(author)
    job.tries = 3
    job.queue = "mail"

    restored = unsign_job(sign_job(job)).job

    assert (restored.tries, restored.queue) == (3, "mail")


def test_jobs_defined_in_a_function_are_rejected() -> None:
    class LocalJob(Job):
        def handle(self) -> None:
            pass

    with pytest.raises(TypeError, match="importable"):
        sign_job(LocalJob())


def test_unserializable_attributes_are_rejected_at_signing(author: Author) -> None:
    job = SendWelcome(author)
    job.greeting = b"bytes"  # type: ignore[assignment]  # the error under test

    with pytest.raises(TypeError):
        sign_job(job)


def test_sign_job_only_accepts_jobs() -> None:
    with pytest.raises(TypeError, match="Job"):
        sign_job(object())  # type: ignore[arg-type]  # the error under test


@pytest.mark.parametrize(
    "token",
    [
        pytest.param("", id="empty"),
        pytest.param('{"job": "x"}', id="unsigned"),
        pytest.param(FORGED_TOKEN, id="forged"),
    ],
)
def test_unsigned_or_forged_tokens_are_rejected(token: str) -> None:
    with pytest.raises(InvalidSignature):
        unsign_job(token)


def test_tampered_payloads_are_rejected(author: Author) -> None:
    token = sign_job(SendWelcome(author))

    with pytest.raises(InvalidSignature):
        unsign_job(token.replace("Hello", "Bye"))


def test_payloads_signed_for_another_purpose_are_rejected() -> None:
    token = signing.sign({"job": SEND_WELCOME, "data": {}, "retry_until": None}, purpose="mail")

    with pytest.raises(InvalidSignature):
        unsign_job(token)


@pytest.mark.parametrize("token", [None, b"bytes", {"job": "x"}, 1])
def test_non_string_tokens_are_rejected(token: object) -> None:
    with pytest.raises(TypeError, match="signed string"):
        unsign_job(token)


def valid(**overrides: object) -> dict[str, object]:
    """A well-formed payload, with one part replaced by the test."""
    return {"job": SEND_WELCOME, "data": {}, "retry_until": None, "unique_lock": None, **overrides}


KEYS_ERROR = "must have exactly the keys"


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        pytest.param([SEND_WELCOME, {}], KEYS_ERROR, id="not-a-dict"),
        pytest.param(
            {"job": SEND_WELCOME, "retry_until": None, "unique_lock": None},
            KEYS_ERROR,
            id="no-data",
        ),
        pytest.param(
            {"data": {}, "retry_until": None, "unique_lock": None}, KEYS_ERROR, id="no-job"
        ),
        pytest.param(
            {"job": SEND_WELCOME, "data": {}, "unique_lock": None}, KEYS_ERROR, id="no-retry-until"
        ),
        pytest.param(
            {"job": SEND_WELCOME, "data": {}, "retry_until": None}, KEYS_ERROR, id="no-unique-lock"
        ),
        pytest.param(valid(unique_lock="k"), "unique_lock", id="lock-not-dict"),
        pytest.param(valid(unique_lock={"key": "k"}), "unique_lock", id="lock-without-owner"),
        pytest.param(
            valid(unique_lock={"key": "k", "owner": 5}), "unique_lock", id="lock-owner-not-str"
        ),
        pytest.param(
            valid(unique_lock={"key": "k", "owner": "o", "x": 1}), "unique_lock", id="lock-extra"
        ),
        pytest.param(valid(extra=1), KEYS_ERROR, id="extra-key"),
        pytest.param(valid(job=7), "str class path", id="job-not-str"),
        pytest.param(valid(data=[]), "dict of attributes", id="data-not-dict"),
        pytest.param(valid(retry_until="tomorrow"), "retry_until", id="deadline-not-datetime"),
        pytest.param(valid(job="tests.testapp.jobs:NotAJob"), "subclass of Job", id="not-a-job"),
        pytest.param(
            valid(job="tests.testapp.nope:SendWelcome"), "can't be imported", id="no-module"
        ),
        pytest.param(valid(job="SendWelcome"), "module:Qualname", id="malformed-path"),
        pytest.param(valid(job="fiction_kit.queue.jobs:Job"), "abstract", id="abstract-job"),
    ],
)
def test_malformed_payloads_raise_invalid_payload(payload: object, message: str) -> None:
    with pytest.raises(InvalidPayload, match=message):
        unsign_job(signed(payload))


def test_a_deleted_model_raises_model_not_found(author: Author) -> None:
    token = sign_job(SendWelcome(author))
    author.delete()

    with pytest.raises(ModelNotFound):
        unsign_job(token)


def test_errors_never_include_payload_values() -> None:
    token = signed(valid(job="tests.testapp.jobs:NotAJob", data={"secret": "topsecret"}))

    with pytest.raises(InvalidPayload) as error:
        unsign_job(token)

    assert "topsecret" not in str(error.value)


def test_peek_job_class_reads_the_class_without_loading_models(author: Author) -> None:
    token = sign_job(SendWelcome(author))
    author.delete()  # decoding would now raise ModelNotFound; peeking doesn't decode

    assert peek_job_class(token) == "tests.testapp.jobs:SendWelcome"


@pytest.mark.parametrize(
    "token",
    [
        pytest.param('{"job": "tests.testapp.jobs:FailingJob"}:forged', id="forged"),
        pytest.param(signing.sign({"no": "job key"}, purpose=PAYLOAD_PURPOSE), id="no-job-key"),
        pytest.param(signing.sign({"job": 5}, purpose=PAYLOAD_PURPOSE), id="job-not-str"),
        pytest.param(signing.sign(["a list"], purpose=PAYLOAD_PURPOSE), id="not-a-dict"),
        pytest.param(signing.sign({"job": "x"}, purpose="mail"), id="other-purpose"),
    ],
)
def test_peek_job_class_returns_none_for_payloads_it_cant_trust(token: str) -> None:
    assert peek_job_class(token) is None

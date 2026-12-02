from collections.abc import Iterator

import pytest

from fiction_kit import signing
from fiction_kit.queue import Job
from fiction_kit.queue.payload import PAYLOAD_PURPOSE, sign_job, unsign_job
from fiction_kit.serialization import InvalidPayload, ModelNotFound
from fiction_kit.signing import InvalidSignature
from tests.testapp import jobs
from tests.testapp.jobs import SendWelcome
from tests.testapp.models import Author

FORGED_TOKEN = '{"job": "tests.testapp.jobs:SendWelcome", "data": {}}:forged'


@pytest.fixture(autouse=True)
def clear_job_log() -> Iterator[None]:
    jobs.handled.clear()
    yield
    jobs.handled.clear()


@pytest.fixture
def author(db: None) -> Author:
    return Author.objects.create(name="Ada", email="ada@example.com")


def signed(value: object) -> str:
    return signing.sign(value, purpose=PAYLOAD_PURPOSE)


def test_a_job_round_trips_without_rerunning_init(author: Author) -> None:
    job = SendWelcome(author, greeting="Hi")

    restored = unsign_job(sign_job(job))

    assert type(restored) is SendWelcome
    assert isinstance(restored, SendWelcome)
    assert restored.greeting == "Hi"
    assert restored.author == author
    assert jobs.handled == [("init", "Hi")]


def test_models_are_refetched_not_copied(author: Author) -> None:
    token = sign_job(SendWelcome(author))
    Author.objects.filter(pk=author.pk).update(name="Ada Lovelace")

    restored = unsign_job(token)

    assert isinstance(restored, SendWelcome)
    assert restored.author is not author
    assert restored.author.name == "Ada Lovelace"


def test_payload_holds_the_class_path_and_instance_attributes_only(author: Author) -> None:
    payload = signing.unsign(sign_job(SendWelcome(author)), purpose=PAYLOAD_PURPOSE)

    assert payload == {
        "job": "tests.testapp.jobs:SendWelcome",
        "data": {"author": author, "greeting": "Hello"},
    }


def test_payload_stores_a_model_reference_not_its_fields(author: Author) -> None:
    payload_json = sign_job(SendWelcome(author)).rpartition(":")[0]

    assert "ada@example.com" not in payload_json


def test_instance_overrides_of_options_survive_the_round_trip(author: Author) -> None:
    job = SendWelcome(author)
    job.tries = 3
    job.queue = "mail"

    restored = unsign_job(sign_job(job))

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
    token = signing.sign({"job": "tests.testapp.jobs:SendWelcome", "data": {}}, purpose="mail")

    with pytest.raises(InvalidSignature):
        unsign_job(token)


@pytest.mark.parametrize("token", [None, b"bytes", {"job": "x"}, 1])
def test_non_string_tokens_are_rejected(token: object) -> None:
    with pytest.raises(TypeError, match="signed string"):
        unsign_job(token)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(["tests.testapp.jobs:SendWelcome", {}], id="not-a-dict"),
        pytest.param({"job": "tests.testapp.jobs:SendWelcome"}, id="no-data"),
        pytest.param({"data": {}}, id="no-job"),
        pytest.param(
            {"job": "tests.testapp.jobs:SendWelcome", "data": {}, "extra": 1}, id="extra-key"
        ),
        pytest.param({"job": 7, "data": {}}, id="job-not-str"),
        pytest.param({"job": "tests.testapp.jobs:SendWelcome", "data": []}, id="data-not-dict"),
        pytest.param({"job": "tests.testapp.jobs:NotAJob", "data": {}}, id="not-a-job"),
        pytest.param({"job": "tests.testapp.nope:SendWelcome", "data": {}}, id="missing-module"),
        pytest.param({"job": "SendWelcome", "data": {}}, id="malformed-path"),
        pytest.param({"job": "fiction_kit.queue.jobs:Job", "data": {}}, id="abstract-job"),
    ],
)
def test_malformed_payloads_raise_invalid_payload(payload: object) -> None:
    with pytest.raises(InvalidPayload):
        unsign_job(signed(payload))


def test_a_deleted_model_raises_model_not_found(author: Author) -> None:
    token = sign_job(SendWelcome(author))
    author.delete()

    with pytest.raises(ModelNotFound):
        unsign_job(token)


def test_errors_never_include_payload_values() -> None:
    token = signed({"job": "tests.testapp.jobs:NotAJob", "data": {"secret": "topsecret"}})

    with pytest.raises(InvalidPayload) as error:
        unsign_job(token)

    assert "topsecret" not in str(error.value)

import datetime
import json
from collections.abc import Callable
from decimal import Decimal

import pytest
from django.test import override_settings

from fiction_kit.serialization import RESERVED_KEY, PayloadError, dumps
from fiction_kit.signing import InvalidSignature, sign, unsign, verify
from tests.testapp.models import Author

QUEUE = "queue"
VALUE = {"when": datetime.datetime(2026, 12, 1, tzinfo=datetime.UTC), "amount": Decimal("9.99")}


def test_signed_value_roundtrips() -> None:
    assert unsign(sign(VALUE, purpose=QUEUE), purpose=QUEUE) == VALUE


@pytest.mark.django_db
def test_signed_model_is_refetched_on_unsign() -> None:
    author = Author.objects.create(name="Ada")

    assert unsign(sign({"author": author}, purpose=QUEUE), purpose=QUEUE) == {"author": author}


def test_token_keeps_the_json_payload_readable() -> None:
    token = sign(VALUE, purpose=QUEUE)

    assert token.startswith(dumps(VALUE) + ":")


def test_payload_signed_for_one_purpose_is_rejected_for_another() -> None:
    token = sign(VALUE, purpose="mail")

    with pytest.raises(InvalidSignature):
        unsign(token, purpose=QUEUE)


def tamper_payload(token: str) -> str:
    payload, signature = token.rsplit(":", 1)
    return payload.replace("9.99", "0.01") + ":" + signature


def tamper_signature(token: str) -> str:
    payload, signature = token.rsplit(":", 1)
    flipped = "A" if signature[0] != "A" else "B"
    return f"{payload}:{flipped}{signature[1:]}"


@pytest.mark.parametrize(
    "tamper",
    [
        tamper_payload,
        tamper_signature,
        lambda token: token[:-1],
        lambda token: token.rsplit(":", 1)[0],
        lambda token: "",
        lambda token: token + "x",
    ],
)
def test_tampered_tokens_are_rejected(tamper: Callable[[str], str]) -> None:
    token = tamper(sign(VALUE, purpose=QUEUE))

    with pytest.raises(InvalidSignature) as error:
        unsign(token, purpose=QUEUE)

    assert isinstance(error.value, PayloadError)


def test_signature_is_verified_before_the_payload_is_decoded() -> None:
    # Valid JSON that would make the decoder import a module, but with a forged signature.
    forged = json.dumps({RESERVED_KEY: "enum", "cls": "tests.no_such_module:Evil", "v": 1})

    with pytest.raises(InvalidSignature):
        unsign(f"{forged}:forged-signature", purpose=QUEUE)


def test_payload_signed_with_another_secret_key_is_rejected() -> None:
    with override_settings(SECRET_KEY="another-secret-key-for-tests"):
        token = sign(VALUE, purpose=QUEUE)

    with pytest.raises(InvalidSignature):
        unsign(token, purpose=QUEUE)


def test_rotated_key_still_verifies_through_secret_key_fallbacks() -> None:
    with override_settings(SECRET_KEY="old-secret-key-for-tests"):
        token = sign(VALUE, purpose=QUEUE)

    with override_settings(
        SECRET_KEY="new-secret-key-for-tests", SECRET_KEY_FALLBACKS=["old-secret-key-for-tests"]
    ):
        assert unsign(token, purpose=QUEUE) == VALUE
    with (
        override_settings(SECRET_KEY="new-secret-key-for-tests", SECRET_KEY_FALLBACKS=[]),
        pytest.raises(InvalidSignature),
    ):
        unsign(token, purpose=QUEUE)


def test_invalid_signature_message_never_includes_the_payload() -> None:
    token = sign({"secret": "topsecret"}, purpose=QUEUE)

    with pytest.raises(InvalidSignature) as error:
        unsign(tamper_signature(token), purpose=QUEUE)

    assert "topsecret" not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__


@pytest.mark.parametrize("purpose", ["", "Queue", "queue mail", "queue:mail", "1queue"])
def test_invalid_purpose_is_rejected(purpose: str) -> None:
    with pytest.raises(ValueError, match="purpose"):
        sign(VALUE, purpose=purpose)
    with pytest.raises(ValueError, match="purpose"):
        unsign("anything", purpose=purpose)


def test_unsupported_values_are_rejected_when_signing() -> None:
    with pytest.raises(TypeError):
        sign(object(), purpose=QUEUE)


def test_verify_returns_the_payload_json_without_decoding_it() -> None:
    token = sign(VALUE, purpose=QUEUE)

    assert json.loads(verify(token, purpose=QUEUE)) == json.loads(dumps(VALUE))


def test_verify_rejects_a_forged_signature() -> None:
    with pytest.raises(InvalidSignature):
        verify('{"a": 1}:forged-signature', purpose=QUEUE)

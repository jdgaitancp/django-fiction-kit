import datetime
import enum
import json
import uuid
from decimal import Decimal

import pytest
from django.test import override_settings

from fiction_kit.serialization import (
    RESERVED_KEY,
    InvalidPayload,
    ModelNotFound,
    PayloadError,
    dumps,
    loads,
)
from tests.testapp.models import Author, Document, Subscription


class Color(enum.Enum):
    RED = "red"
    BLUE = "blue"


class Priority(enum.IntEnum):
    LOW = 1
    HIGH = 2


class Outer:
    class Size(enum.StrEnum):
        SMALL = "s"


NOT_AN_ENUM = "tests.test_serialization:Outer"
UTC_MOMENT = datetime.datetime(2026, 12, 1, 8, 30, 15, 123456, tzinfo=datetime.UTC)


def roundtrip(value: object) -> object:
    return loads(dumps(value))


# --- Plain JSON values ------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [None, True, False, 0, -7, 3.5, "", "héllo", [], {}, [1, "a", None], {"a": {"b": [1, 2]}}],
)
def test_plain_json_values_roundtrip(value: object) -> None:
    assert roundtrip(value) == value


def test_bool_stays_bool_and_int_stays_int() -> None:
    result = roundtrip([True, 1])

    assert isinstance(result, list)
    assert [type(item) for item in result] == [bool, int]


def test_output_is_a_json_string() -> None:
    assert json.loads(dumps({"a": [1, 2]})) == {"a": [1, 2]}


# --- Rich types ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        UTC_MOMENT,
        UTC_MOMENT.astimezone(datetime.timezone(datetime.timedelta(hours=-6))),
        datetime.date(2026, 2, 28),
        uuid.UUID("12345678-1234-5678-1234-567812345678"),
        Decimal("10.10"),
        Decimal("-0.0001"),
        Decimal("NaN"),
        Color.BLUE,
        Priority.HIGH,
        Outer.Size.SMALL,
        (1, "a"),
        (),
        {1, 2, 3},
        frozenset({"x"}),
    ],
)
def test_rich_values_roundtrip_with_their_exact_type(value: object) -> None:
    result = roundtrip(value)

    assert type(result) is type(value)
    if isinstance(value, Decimal) and value.is_nan():
        assert isinstance(result, Decimal) and result.is_nan()
    else:
        assert result == value


def test_decimal_keeps_its_exponent() -> None:
    assert str(roundtrip(Decimal("10.10"))) == "10.10"


def test_aware_datetime_keeps_its_utc_offset() -> None:
    offset = datetime.timezone(datetime.timedelta(hours=-6))
    result = roundtrip(UTC_MOMENT.astimezone(offset))

    assert isinstance(result, datetime.datetime)
    assert result.utcoffset() == datetime.timedelta(hours=-6)


def test_date_is_not_confused_with_datetime() -> None:
    assert type(roundtrip(datetime.date(2026, 1, 1))) is datetime.date


def test_rich_values_nested_in_containers_roundtrip() -> None:
    value = {"when": UTC_MOMENT, "items": [(Color.RED, Decimal("1.5"))], "tags": {"a"}}

    assert roundtrip(value) == value


# --- Strict rejections at encode time ---------------------------------------------------


@override_settings(USE_TZ=True)
def test_naive_datetime_is_rejected_when_use_tz_is_on() -> None:
    with pytest.raises(TypeError, match="naive datetime"):
        dumps(datetime.datetime(2026, 12, 1, 8, 30))


@override_settings(USE_TZ=False)
def test_naive_datetime_is_allowed_when_use_tz_is_off() -> None:
    naive = datetime.datetime(2026, 12, 1, 8, 30)

    assert roundtrip(naive) == naive


@pytest.mark.parametrize(
    ("value", "type_name"),
    [
        (object(), "object"),
        (b"bytes", "bytes"),
        (datetime.time(8, 30), "time"),
        (datetime.timedelta(seconds=5), "timedelta"),
        (complex(1, 2), "complex"),
    ],
)
def test_unsupported_types_raise_a_type_error_naming_the_type(
    value: object, type_name: str
) -> None:
    with pytest.raises(TypeError, match=rf"\b{type_name}\b"):
        dumps(value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_floats_are_rejected(value: float) -> None:
    with pytest.raises(TypeError, match="finite"):
        dumps(value)


def test_non_string_dict_keys_are_rejected() -> None:
    with pytest.raises(TypeError, match="keys must be str"):
        dumps({1: "one"})


def test_user_dict_using_the_reserved_key_is_rejected() -> None:
    with pytest.raises(TypeError, match="reserved"):
        dumps({RESERVED_KEY: "spoof"})


def test_enum_defined_inside_a_function_is_rejected() -> None:
    class Local(enum.Enum):
        A = 1

    with pytest.raises(TypeError, match="importable"):
        dumps(Local.A)


def test_encode_errors_never_include_the_value() -> None:
    with pytest.raises(TypeError) as error:
        dumps({"secret": b"topsecret"})

    assert "topsecret" not in str(error.value)


def test_enum_is_stored_by_module_and_qualified_name() -> None:
    payload = json.loads(dumps(Outer.Size.SMALL))

    assert payload == {
        RESERVED_KEY: "enum",
        "cls": "tests.test_serialization:Outer.Size",
        "v": "s",
    }


# --- Models ----------------------------------------------------------------------------


@pytest.mark.django_db
def test_model_is_stored_as_a_reference_without_field_data() -> None:
    author = Author.objects.create(name="Ada", email="ada@example.com")

    payload = json.loads(dumps(author))

    assert payload == {RESERVED_KEY: "model", "model": "testapp.author", "pk": author.pk}
    assert "ada@example.com" not in dumps(author)


@pytest.mark.django_db
def test_model_is_refetched_fresh_from_the_database() -> None:
    author = Author.objects.create(name="Ada")
    payload = dumps(author)
    Author.objects.filter(pk=author.pk).update(name="Ada Lovelace")

    result = loads(payload)

    assert isinstance(result, Author)
    assert result.pk == author.pk
    assert result.name == "Ada Lovelace"


@pytest.mark.django_db
def test_model_with_uuid_primary_key_roundtrips() -> None:
    document = Document.objects.create(title="Spec")

    result = roundtrip({"doc": document})

    assert result == {"doc": document}


@pytest.mark.django_db
def test_model_hidden_by_its_default_manager_is_still_found() -> None:
    subscription = Subscription.objects.create(active=False)

    assert roundtrip(subscription) == subscription


@pytest.mark.django_db
def test_deleted_model_raises_model_not_found() -> None:
    author = Author.objects.create(name="Ada")
    payload = dumps(author)
    author.delete()

    with pytest.raises(ModelNotFound, match=r"testapp\.author") as error:
        loads(payload)

    assert isinstance(error.value, PayloadError)
    assert error.value.model_label == "testapp.author"


def test_unsaved_model_is_rejected() -> None:
    with pytest.raises(TypeError, match="unsaved"):
        dumps(Author(name="Ada"))


# --- Invalid payloads at decode time ----------------------------------------------------


def tagged(tag: str, **fields: object) -> str:
    return json.dumps({RESERVED_KEY: tag, **fields})


@pytest.mark.parametrize(
    "payload",
    [
        "not json",
        "{",
        "NaN",
        tagged("no-such-tag", v=1),
        tagged("datetime", v="yesterday"),
        tagged("datetime", v=5),
        tagged("date", v="2026-13-40"),
        tagged("uuid", v="not-a-uuid"),
        tagged("decimal", v="ten"),
        tagged("decimal", v=10),
        tagged("tuple", v="abc"),
        tagged("set", v={"a": 1}),
        tagged("set", v=[[1, 2]]),
        json.dumps({RESERVED_KEY: 5, "v": 1}),
        tagged("tuple"),
        tagged("enum", cls="tests.test_serialization:Color", v="green"),
        tagged("enum", cls="tests.no_such_module:Color", v="red"),
        tagged("enum", cls="tests.test_serialization:Missing", v="red"),
        tagged("enum", cls=NOT_AN_ENUM, v="red"),
        tagged("enum", cls="Color", v="red"),
        tagged("enum", cls="tests.test_serialization.Color", v="red"),
        tagged("enum", cls="a:b:c", v="red"),
        tagged("enum", cls=7, v="red"),
        tagged("model", model="testapp.nosuchmodel", pk=1),
        tagged("model", model="not-a-label", pk=1),
        tagged("model", model=["testapp", "author"], pk=1),
        tagged("model", model="testapp.author"),
    ],
)
def test_malformed_payloads_raise_invalid_payload(payload: str) -> None:
    with pytest.raises(InvalidPayload) as error:
        loads(payload)

    assert isinstance(error.value, PayloadError)


@pytest.mark.django_db
def test_model_pk_of_the_wrong_type_raises_invalid_payload() -> None:
    with pytest.raises(InvalidPayload):
        loads(tagged("model", model="testapp.document", pk="not-a-uuid"))


def test_decode_errors_never_include_payload_values() -> None:
    with pytest.raises(InvalidPayload) as error:
        loads(tagged("uuid", v="topsecret"))

    assert "topsecret" not in str(error.value)

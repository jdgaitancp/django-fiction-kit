"""JSON-only payload codec for jobs, mail and notifications.

Never pickle: every payload is plain JSON. Values JSON can't represent exactly are stored
as tagged objects, ``{"__fiction__": "<tag>", ...}``. Models are stored as a reference
(``{"model": "app_label.model", "pk": ...}``) and re-fetched on decode, like Laravel's
``SerializesModels``.

Security: decoding an Enum imports its module by path. Only decode payloads whose
signature has been verified (see ``fiction_kit.signing``).

Error messages never include payload values, which may hold personal data.
"""

import datetime
import enum
import importlib
import json
import math
import uuid
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

RESERVED_KEY = "__fiction__"
ENUM_PATH_SEPARATOR = ":"


class PayloadError(Exception):
    """Base class for errors raised while decoding a payload."""


class InvalidPayload(PayloadError):
    """The payload is malformed or refers to something that can't be loaded."""


class ModelNotFound(PayloadError):
    """A model referenced by the payload no longer exists in the database."""

    def __init__(self, model_label: str, pk: object) -> None:
        super().__init__(f"{model_label} referenced by the payload no longer exists.")
        self.model_label = model_label
        self.pk = pk


# --- Encoding --------------------------------------------------------------------------


def dumps(value: object) -> str:
    """Encode ``value`` as a JSON string, raising ``TypeError`` for unsupported values."""
    return json.dumps(_encode(value), allow_nan=False, separators=(",", ":"))


def _encode(value: object) -> object:
    # Order matters: IntEnum/StrEnum are int/str, bool is int, datetime is date.
    if isinstance(value, enum.Enum):
        return _encode_enum(value)
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError("Cannot serialize a float that isn't finite (NaN or infinity).")
        return value
    if isinstance(value, models.Model):
        return _encode_model(value)
    if isinstance(value, datetime.datetime):
        if settings.USE_TZ and value.utcoffset() is None:
            raise TypeError("Cannot serialize a naive datetime while USE_TZ is True.")
        return _tagged("datetime", v=value.isoformat())
    if isinstance(value, datetime.date):
        return _tagged("date", v=value.isoformat())
    if isinstance(value, uuid.UUID):
        return _tagged("uuid", v=str(value))
    if isinstance(value, Decimal):
        return _tagged("decimal", v=str(value))
    # Exact container types only: a subclass (namedtuple, OrderedDict...) would come back
    # as its base type, silently.
    if type(value) is list:
        return [_encode(item) for item in value]
    if type(value) is tuple:
        return _tagged("tuple", v=[_encode(item) for item in value])
    if type(value) is set or type(value) is frozenset:
        return _tagged(type(value).__name__, v=[_encode(item) for item in value])
    if type(value) is dict:
        return _encode_dict(value)
    raise TypeError(f"Cannot serialize a value of type {type(value).__qualname__}.")


def _encode_dict(value: dict[object, object]) -> dict[str, object]:
    encoded: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise TypeError(f"Dict keys must be str, got {type(key).__qualname__}.")
        if key == RESERVED_KEY:
            raise TypeError(f"Dict key {RESERVED_KEY!r} is reserved by django-fiction-kit.")
        encoded[key] = _encode(item)
    return encoded


def _encode_enum(value: enum.Enum) -> dict[str, object]:
    enum_class = type(value)
    if "<locals>" in enum_class.__qualname__:
        raise TypeError(
            f"Enum {enum_class.__qualname__} must be importable: define it at module level."
        )
    path = f"{enum_class.__module__}{ENUM_PATH_SEPARATOR}{enum_class.__qualname__}"
    return _tagged("enum", cls=path, v=_encode(value.value))


def _encode_model(value: models.Model) -> dict[str, object]:
    if value.pk is None:
        raise TypeError(f"Cannot serialize an unsaved {value._meta.label} instance.")
    return _tagged("model", model=value._meta.label_lower, pk=_encode(value.pk))


def _tagged(tag: str, **fields: object) -> dict[str, object]:
    return {RESERVED_KEY: tag, **fields}


# --- Decoding --------------------------------------------------------------------------


def loads(data: str | bytes) -> object:
    """Decode a payload produced by ``dumps``.

    Raises ``InvalidPayload`` for malformed data and ``ModelNotFound`` for deleted models.
    """
    try:
        raw: object = json.loads(data, parse_constant=_reject_constant)
    except ValueError:  # JSONDecodeError and UnicodeDecodeError are both ValueErrors.
        raise InvalidPayload("Payload is not valid JSON.") from None
    return _decode(raw)


def _reject_constant(name: str) -> object:
    raise ValueError(f"{name} is not allowed in payloads.")


def _decode(value: object) -> object:
    if isinstance(value, list):
        return [_decode(item) for item in value]
    if isinstance(value, dict):
        if RESERVED_KEY in value:
            return _decode_tagged(value)
        return {key: _decode(item) for key, item in value.items()}
    return value


def _decode_tagged(value: Mapping[str, object]) -> object:
    tag = value[RESERVED_KEY]
    decoder = _DECODERS.get(tag) if isinstance(tag, str) else None
    if decoder is None:
        raise InvalidPayload("Payload contains an unknown type tag.")
    return decoder(value)


def _field[T](value: Mapping[str, object], name: str, expected: type[T]) -> T:
    field = value.get(name)
    if not isinstance(field, expected):
        tag = value[RESERVED_KEY]
        raise InvalidPayload(f"Payload {tag} value has a missing or invalid {name!r} field.")
    return field


def _decode_datetime(value: Mapping[str, object]) -> datetime.datetime:
    try:
        return datetime.datetime.fromisoformat(_field(value, "v", str))
    except ValueError:
        raise InvalidPayload("Payload contains an invalid datetime.") from None


def _decode_date(value: Mapping[str, object]) -> datetime.date:
    try:
        return datetime.date.fromisoformat(_field(value, "v", str))
    except ValueError:
        raise InvalidPayload("Payload contains an invalid date.") from None


def _decode_uuid(value: Mapping[str, object]) -> uuid.UUID:
    try:
        return uuid.UUID(_field(value, "v", str))
    except ValueError:
        raise InvalidPayload("Payload contains an invalid UUID.") from None


def _decode_decimal(value: Mapping[str, object]) -> Decimal:
    try:
        return Decimal(_field(value, "v", str))
    except InvalidOperation:
        raise InvalidPayload("Payload contains an invalid decimal.") from None


def _decode_items(value: Mapping[str, object]) -> list[object]:
    return [_decode(item) for item in _field(value, "v", list)]


def _decode_set(value: Mapping[str, object]) -> set[object]:
    try:
        return set(_decode_items(value))
    except TypeError:  # An unhashable item, which ``dumps`` never produces.
        raise InvalidPayload("Payload contains a set with unhashable items.") from None


def _decode_frozenset(value: Mapping[str, object]) -> frozenset[object]:
    return frozenset(_decode_set(value))


def _decode_enum(value: Mapping[str, object]) -> enum.Enum:
    path = _field(value, "cls", str)
    enum_class = _import_enum(path)
    try:
        return enum_class(_decode(value.get("v")))
    except ValueError:
        raise InvalidPayload(f"Payload has an invalid value for enum {path}.") from None


def _import_enum(path: str) -> type[enum.Enum]:
    module_name, separator, qualname = path.partition(ENUM_PATH_SEPARATOR)
    if not separator or not module_name or ENUM_PATH_SEPARATOR in qualname:
        raise InvalidPayload(f"Payload enum path {path!r} must look like 'module:Qualname'.")
    try:
        target: object = importlib.import_module(module_name)
        for attribute in qualname.split("."):
            target = getattr(target, attribute)
    except (ImportError, AttributeError):
        raise InvalidPayload(f"Payload enum {path} can't be imported.") from None
    if not (isinstance(target, type) and issubclass(target, enum.Enum)):
        raise InvalidPayload(f"Payload enum path {path} doesn't point to an Enum.")
    return target


def _decode_model(value: Mapping[str, object]) -> models.Model:
    label = _field(value, "model", str)
    if "pk" not in value:
        raise InvalidPayload(f"Payload reference to {label} has no primary key.")
    try:
        model = apps.get_model(label)
    except (LookupError, ValueError):
        raise InvalidPayload(f"Payload refers to unknown model {label!r}.") from None
    pk = _decode(value["pk"])
    # _base_manager: a custom default manager's filters must not hide an existing row,
    # just as Laravel restores models without global scopes.
    try:
        instance: models.Model = model._base_manager.get(pk=pk)
    except model.DoesNotExist:
        raise ModelNotFound(label, pk) from None
    except (ValidationError, ValueError, TypeError):
        raise InvalidPayload(f"Payload has an invalid primary key for {label}.") from None
    return instance


_DECODERS: dict[str, Callable[[Mapping[str, object]], object]] = {
    "datetime": _decode_datetime,
    "date": _decode_date,
    "uuid": _decode_uuid,
    "decimal": _decode_decimal,
    "tuple": lambda value: tuple(_decode_items(value)),
    "set": _decode_set,
    "frozenset": _decode_frozenset,
    "enum": _decode_enum,
    "model": _decode_model,
}

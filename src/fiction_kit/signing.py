"""Sign and verify payloads before they leave or re-enter the process.

Tokens look like ``<json payload>:<signature>``: the payload stays readable in the broker
and the failed-jobs table, and the HMAC-SHA256 signature (Django's ``Signer``, keyed by
``SECRET_KEY`` with ``SECRET_KEY_FALLBACKS`` for rotation) protects it. Tokens don't
expire: delayed and retried jobs may run days later; ``retry_until`` limits jobs instead.

Each purpose gets its own salt, so a payload signed for one feature (e.g. ``"mail"``)
is rejected by another (e.g. ``"queue"``).
"""

import re

from django.core import signing

from fiction_kit import serialization
from fiction_kit.serialization import PayloadError

SALT_PREFIX = "fiction_kit.signing"
PURPOSE_PATTERN = re.compile(r"[a-z][a-z0-9_]*")


class InvalidSignature(PayloadError):
    """The payload's signature is missing, forged, or was made for another purpose or key."""


def sign(value: object, *, purpose: str) -> str:
    """Serialize ``value`` and return a signed token. Raises ``TypeError`` for unsupported
    values (see ``fiction_kit.serialization``)."""
    return _signer(purpose).sign(serialization.dumps(value))


def unsign(token: str, *, purpose: str) -> object:
    """Verify ``token`` and decode its payload. The signature is checked before any
    decoding, so a forged payload never reaches the decoder."""
    return serialization.loads(verify(token, purpose=purpose))


def verify(token: str, *, purpose: str) -> str:
    """Verify ``token`` and return its payload as raw JSON, without decoding it: no models
    are fetched and no modules imported. Raises ``InvalidSignature``."""
    try:
        return _signer(purpose).unsign(token)
    except signing.BadSignature:
        raise InvalidSignature("Payload signature is invalid.") from None


def _signer(purpose: str) -> signing.Signer:
    if not PURPOSE_PATTERN.fullmatch(purpose):
        raise ValueError(
            f"Signing purpose {purpose!r} must be lowercase letters, digits or underscores, "
            "starting with a letter."
        )
    return signing.Signer(salt=f"{SALT_PREFIX}.{purpose}")

"""Helpers for validating ``FICTION`` settings with consistent, value-free messages.

Messages name keys and types only: settings hold passwords and API keys.
"""

import difflib
from collections.abc import Sequence

from django.core.exceptions import ImproperlyConfigured


def expect_dict(value: object, where: str) -> dict[object, object]:
    """Return ``value`` if it's a dict, else raise ``ImproperlyConfigured``."""
    if not isinstance(value, dict):
        raise ImproperlyConfigured(f"{where} must be a dict, got {type(value).__name__}.")
    return value


def reject_unknown_keys(value: dict[object, object], valid: Sequence[str], where: str) -> None:
    """Raise ``ImproperlyConfigured`` for the first key of ``value`` not in ``valid``."""
    for key in value:
        if key not in valid:
            raise ImproperlyConfigured(unknown_name_message(key, valid, what="key", where=where))


def unknown_name_message(
    name: object, valid: Sequence[str], *, what: str, where: str | None = None
) -> str:
    """``Unknown <what> 'name' in <where>. Did you mean 'x'? Valid <what>s: ...``.

    Only pass names (keys, connection names), never setting values.
    """
    location = f" in {where}" if where else ""
    message = f"Unknown {what} {name!r}{location}."
    if isinstance(name, str):
        suggestions = difflib.get_close_matches(name, valid, n=1)
        if suggestions:
            message += f" Did you mean {suggestions[0]!r}?"
    return f"{message} Valid {what}s: {', '.join(valid)}."

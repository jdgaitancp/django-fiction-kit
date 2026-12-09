"""Checks for values given in code (job options, middleware, limits), with messages that
name the value's label and type, never the value itself."""


def check_int(label: str, value: object, *, minimum: int) -> int:
    """Return ``value`` if it's an int of at least ``minimum``; raise ``TypeError`` or
    ``ValueError`` otherwise."""
    # bool is an int subclass, but `tries = True` is a mistake, not 1.
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f"{label} must be an int, got {type(value).__name__}.")
    if value < minimum:
        raise ValueError(f"{label} must be at least {minimum}.")
    return value

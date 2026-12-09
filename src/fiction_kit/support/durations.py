"""Durations given as seconds or a ``timedelta``, as ``dispatch().delay()`` and
``Job.release()`` accept them."""

import datetime
import math


def duration_seconds(
    value: object, *, what: str, accepted: str = "seconds or a timedelta"
) -> float:
    """Return ``value`` as a finite, non-negative number of seconds. ``what`` names the value
    in errors and ``accepted`` lists what the caller takes."""
    if isinstance(value, datetime.timedelta):
        seconds = value.total_seconds()
    elif isinstance(value, int | float) and not isinstance(value, bool):
        seconds = value
    else:
        raise TypeError(f"{what} must be {accepted}, got {type(value).__name__}.")
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{what} must be a finite, non-negative number of seconds.")
    return seconds

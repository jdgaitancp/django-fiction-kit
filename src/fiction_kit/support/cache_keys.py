"""Cache keys built from values the project chooses (lock keys, rate limit keys).

Those values can be anything, e.g. an email address, so they're hashed: the key stays valid
for every cache backend (memcached rejects spaces and keys over 250 characters) and the
cache never holds them in clear text.
"""

import hashlib

# Separates the parts before hashing, so ("ab", "c") and ("a", "bc") never collide.
PART_SEPARATOR = "\0"


def hashed_key(namespace: str, *parts: str) -> str:
    """``<namespace>:<sha256 of the parts>``."""
    digest = hashlib.sha256(PART_SEPARATOR.join(parts).encode()).hexdigest()
    return f"{namespace}:{digest}"

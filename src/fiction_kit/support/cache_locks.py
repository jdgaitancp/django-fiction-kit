"""Owner-tokened locks in Django's ``default`` cache, for ``WithoutOverlapping`` and unique
jobs.

A lock stores a random owner token, and only that owner frees it: if a lock expired and
someone else took it, the old owner leaves it alone. Django's cache has no atomic
compare-and-delete, so there's a tiny window between the check and the delete; lock expiry
bounds it.
"""

import secrets

from django.core.cache import cache

# Bytes of randomness in an owner token.
OWNER_TOKEN_BYTES = 16


def new_owner() -> str:
    return secrets.token_hex(OWNER_TOKEN_BYTES)


def acquire(key: str, owner: str, timeout: int | None) -> bool:
    """Take the lock ``key`` for ``owner``; ``False`` if it's held. ``timeout=None`` means it
    never expires."""
    return bool(cache.add(key, owner, timeout=timeout))


def release(key: str, owner: str) -> None:
    """Free the lock ``key`` if ``owner`` still holds it."""
    if cache.get(key) == owner:
        cache.delete(key)

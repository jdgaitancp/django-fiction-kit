"""Validated, cached access to the ``FICTION`` Django setting.

Sprint 0 validates only the top-level shape. Each feature sprint replaces its section's
``Mapping`` with a typed dataclass that holds its own schema and defaults.
"""

import copy
import difflib
import functools
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.signals import setting_changed
from django.dispatch import receiver

SETTING_NAME = "FICTION"
SECTION_NAMES = ("broadcast", "mail", "queue", "schedule")

type Section = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class FictionConfig:
    broadcast: Section
    mail: Section
    queue: Section
    schedule: Section


@functools.cache
def get_config() -> FictionConfig:
    """Return the validated ``FICTION`` config, raising ``ImproperlyConfigured`` if invalid.

    Error messages name keys and types only: values may hold passwords and API keys.
    """
    raw: object = getattr(settings, SETTING_NAME, {})
    if not isinstance(raw, dict):
        raise ImproperlyConfigured(f"{SETTING_NAME} must be a dict, got {type(raw).__name__}.")
    for key in raw:
        if key not in SECTION_NAMES:
            raise ImproperlyConfigured(_unknown_key_message(key))
    # Deep copy so later changes to the settings dict can't alter the cached config.
    return FictionConfig(**{name: _section(name, raw.get(name, {})) for name in SECTION_NAMES})


def _section(name: str, value: object) -> Section:
    if not isinstance(value, dict):
        raise ImproperlyConfigured(
            f"{SETTING_NAME}[{name!r}] must be a dict, got {type(value).__name__}."
        )
    return MappingProxyType(copy.deepcopy(value))


def _unknown_key_message(key: object) -> str:
    message = f"Unknown key {key!r} in {SETTING_NAME}."
    if isinstance(key, str):
        suggestions = difflib.get_close_matches(key, SECTION_NAMES, n=1)
        if suggestions:
            message += f" Did you mean {suggestions[0]!r}?"
    return f"{message} Valid keys: {', '.join(SECTION_NAMES)}."


@receiver(setting_changed)
def _reset_config_cache(*, setting: str, **kwargs: object) -> None:
    if setting == SETTING_NAME:
        get_config.cache_clear()

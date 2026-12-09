"""Validated, cached access to the ``FICTION`` Django setting.

Each feature sprint replaces its section's ``Mapping`` with a typed dataclass that holds its
own schema and defaults. ``queue`` has one (``fiction_kit.queue.config``); the other sections
are still validated as plain dicts.
"""

import copy
import functools
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from django.conf import settings
from django.core.signals import setting_changed
from django.dispatch import receiver

from fiction_kit.queue.config import QueueConfig, parse_queue_config
from fiction_kit.support.config import expect_dict, reject_unknown_keys

SETTING_NAME = "FICTION"
SECTION_NAMES = ("broadcast", "mail", "queue", "schedule")

# Keys aren't checked until a section gets its own schema, so they may be any type.
type Section = Mapping[object, object]


@dataclass(frozen=True, slots=True)
class FictionConfig:
    broadcast: Section
    mail: Section
    queue: QueueConfig
    schedule: Section


@functools.cache
def get_config() -> FictionConfig:
    """Return the validated ``FICTION`` config, raising ``ImproperlyConfigured`` if invalid.

    Error messages name keys and types only: values may hold passwords and API keys.
    """
    raw = expect_dict(getattr(settings, SETTING_NAME, {}), SETTING_NAME)
    reject_unknown_keys(raw, SECTION_NAMES, SETTING_NAME)
    return FictionConfig(
        broadcast=_section("broadcast", raw.get("broadcast", {})),
        mail=_section("mail", raw.get("mail", {})),
        queue=parse_queue_config(raw.get("queue", {})),
        schedule=_section("schedule", raw.get("schedule", {})),
    )


def _section(name: str, value: object) -> Section:
    """A section without its own schema yet: any dict, copied and read-only."""
    # Deep copy so later changes to the settings dict can't alter the cached config.
    return MappingProxyType(copy.deepcopy(expect_dict(value, f"{SETTING_NAME}[{name!r}]")))


@receiver(setting_changed)
def _reset_config_cache(*, setting: str, **kwargs: object) -> None:
    if setting == SETTING_NAME:
        get_config.cache_clear()

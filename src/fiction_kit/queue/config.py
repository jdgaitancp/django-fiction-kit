"""Schema and defaults for ``FICTION["queue"]``, Laravel's ``config/queue.php``.

Each connection names a driver: a Celery broker (``redis``, ``rabbitmq``) or ``sync``, which
runs jobs immediately in the dispatching process.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from django.core.exceptions import ImproperlyConfigured

from fiction_kit.support.config import expect_dict, reject_unknown_keys, unknown_name_message
from fiction_kit.support.importing import ImportPathError, parse_path

type Driver = Literal["redis", "rabbitmq", "sync"]
# Laravel's failed-job drivers, minus the ones a single Postgres table makes redundant.
type FailedDriver = Literal["database", "null"]

DRIVERS: tuple[Driver, ...] = ("redis", "rabbitmq", "sync")
FAILED_DRIVERS: tuple[FailedDriver, ...] = ("database", "null")
FAILED_KEYS = ("driver",)
SYNC_CONNECTION = "sync"
DEFAULT_QUEUE = "default"
# Celery's own default visibility_timeout. Laravel's 90 s is too low with late acks:
# Redis would redeliver any job still running or delayed past it (see ADR 0001).
DEFAULT_RETRY_AFTER = 3600

URL_SCHEMES: Mapping[Driver, tuple[str, ...]] = {
    "redis": ("redis://", "rediss://"),
    "rabbitmq": ("amqp://", "amqps://"),
}
CONNECTION_KEYS: Mapping[Driver, tuple[str, ...]] = {
    "redis": ("driver", "url", "queue", "retry_after"),
    "rabbitmq": ("driver", "url", "queue"),
    "sync": ("driver",),
}
QUEUE_KEYS = ("default", "connections", "celery_app", "failed")
WHERE = "FICTION['queue']"


@dataclass(frozen=True, slots=True)
class ConnectionConfig:
    name: str
    driver: Driver
    url: str | None
    """Broker URL; ``None`` for ``sync``."""
    queue: str
    """Queue jobs go to when they don't name one."""
    retry_after: int | None
    """Redis only: seconds before an unacknowledged job is redelivered."""

    def transport_options(self) -> dict[str, object]:
        """Kombu transport options for this connection's broker."""
        if self.retry_after is None:
            return {}
        return {"visibility_timeout": self.retry_after}


@dataclass(frozen=True, slots=True)
class FailedConfig:
    driver: FailedDriver = "database"
    """``database`` records jobs that failed for good in ``fiction_failed_jobs``; ``null``
    records nothing."""


@dataclass(frozen=True, slots=True)
class QueueConfig:
    default: str
    connections: Mapping[str, ConnectionConfig]
    celery_app: str | None = None
    """``module:attribute`` path of the project's Celery app, for ``queue:work``."""
    failed: FailedConfig = FailedConfig()

    def connection(self, name: str | None = None) -> ConnectionConfig:
        """Return the named connection, or the default one. Raises ``ValueError`` for an
        unknown name, e.g. a typo in ``on_connection()``."""
        key = self.default if name is None else name
        try:
            return self.connections[key]
        except KeyError:
            raise ValueError(
                unknown_name_message(key, list(self.connections), what="queue connection")
            ) from None


DEFAULT_CONFIG = QueueConfig(
    default=SYNC_CONNECTION,
    connections=MappingProxyType(
        {
            SYNC_CONNECTION: ConnectionConfig(
                name=SYNC_CONNECTION,
                driver="sync",
                url=None,
                queue=DEFAULT_QUEUE,
                retry_after=None,
            )
        }
    ),
)


def parse_queue_config(value: object) -> QueueConfig:
    """Validate ``FICTION["queue"]``. Raises ``ImproperlyConfigured`` with key names only."""
    section = expect_dict(value, WHERE)
    if not section:
        return DEFAULT_CONFIG
    reject_unknown_keys(section, QUEUE_KEYS, WHERE)
    if "default" not in section:
        raise ImproperlyConfigured(f"{WHERE} needs a 'default' connection.")
    default = section["default"]
    if not isinstance(default, str):
        raise ImproperlyConfigured(
            f"{WHERE}['default'] must be a str, got {type(default).__name__}."
        )
    connections_where = f"{WHERE}['connections']"
    raw_connections = expect_dict(section.get("connections", {}), connections_where)
    connections: dict[str, ConnectionConfig] = {}
    for name, raw in raw_connections.items():
        if not isinstance(name, str) or not name:
            raise ImproperlyConfigured(
                f"Connection names in {connections_where} must be non-empty str."
            )
        connections[name] = _parse_connection(name, raw, connections_where)
    if default not in connections:
        defined = ", ".join(connections) or "none"
        raise ImproperlyConfigured(
            f"{WHERE}['default'] doesn't name a connection. Defined connections: {defined}."
        )
    return QueueConfig(
        default=default,
        connections=MappingProxyType(connections),
        celery_app=_celery_app(section),
        failed=_failed(section),
    )


def _celery_app(section: dict[object, object]) -> str | None:
    """The app's path, checked for shape only: importing it at startup could be circular."""
    path = section.get("celery_app")
    if path is None:
        return None
    message = f"{WHERE}['celery_app'] must be a 'module:attribute' path, e.g. 'proj.celery:app'."
    if not isinstance(path, str):
        raise ImproperlyConfigured(message)
    try:
        parse_path(path, kind="Celery app")
    except ImportPathError:
        raise ImproperlyConfigured(message) from None
    return path


def _failed(section: dict[object, object]) -> FailedConfig:
    if "failed" not in section:
        return FailedConfig()
    where = f"{WHERE}['failed']"
    raw = expect_dict(section["failed"], where)
    reject_unknown_keys(raw, FAILED_KEYS, where)
    if "driver" not in raw:
        raise ImproperlyConfigured(f"{where} needs a 'driver'.")
    return FailedConfig(_choice(raw["driver"], FAILED_DRIVERS, f"{where}['driver']"))


def _parse_connection(name: str, value: object, parent: str) -> ConnectionConfig:
    where = f"{parent}[{name!r}]"
    raw = expect_dict(value, where)
    if "driver" not in raw:
        raise ImproperlyConfigured(f"{where} needs a 'driver'.")
    driver = _choice(raw["driver"], DRIVERS, f"{where}['driver']")
    reject_unknown_keys(raw, CONNECTION_KEYS[driver], where)
    if driver == "sync":
        return ConnectionConfig(name, driver, url=None, queue=DEFAULT_QUEUE, retry_after=None)
    return ConnectionConfig(
        name,
        driver,
        url=_url(raw, driver, where),
        queue=_queue(raw, where),
        retry_after=_retry_after(raw, where) if driver == "redis" else None,
    )


def _choice[T: str](value: object, choices: tuple[T, ...], where: str) -> T:
    """Return the choice equal to ``value``; the error lists choices, never ``value``."""
    for choice in choices:
        if value == choice:
            return choice
    raise ImproperlyConfigured(f"{where} must be one of: {', '.join(choices)}.")


def _url(raw: dict[object, object], driver: Driver, where: str) -> str:
    if "url" not in raw:
        raise ImproperlyConfigured(f"{where} needs a 'url'.")
    url = raw["url"]
    if not isinstance(url, str):
        raise ImproperlyConfigured(f"{where}['url'] must be a str, got {type(url).__name__}.")
    schemes = URL_SCHEMES[driver]
    if not url.startswith(schemes):
        raise ImproperlyConfigured(f"{where}['url'] must start with {' or '.join(schemes)}.")
    return url


def _queue(raw: dict[object, object], where: str) -> str:
    queue = raw.get("queue", DEFAULT_QUEUE)
    if not isinstance(queue, str) or not queue:
        raise ImproperlyConfigured(f"{where}['queue'] must be a non-empty str.")
    return queue


def _retry_after(raw: dict[object, object], where: str) -> int:
    retry_after = raw.get("retry_after", DEFAULT_RETRY_AFTER)
    if not isinstance(retry_after, int) or isinstance(retry_after, bool) or retry_after < 1:
        raise ImproperlyConfigured(f"{where}['retry_after'] must be a positive int.")
    return retry_after

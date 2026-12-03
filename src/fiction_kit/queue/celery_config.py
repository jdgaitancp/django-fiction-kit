"""Celery settings Fiction Kit relies on, applied to the project's own Celery app."""

from collections.abc import Mapping
from types import MappingProxyType

from celery import Celery

# Module import, not `from fiction_kit.conf import get_config`: conf imports this package's
# config module, so a name import here would be circular.
from fiction_kit import conf
from fiction_kit.queue.config import ConnectionConfig

# Never pickle: a pickled message can run arbitrary code in the worker. Results are JSON
# too, so a compromised result backend can't do the same to the process reading them.
JSON_ONLY: Mapping[str, object] = MappingProxyType(
    {
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "result_accept_content": ["json"],
    }
)

# Seconds between a soft time limit (an exception inside handle(), so retries and failed()
# still run) and the hard limit, at which the worker kills the process.
HARD_TIME_LIMIT_GRACE = 5

# App setting holding `queue:work --tries`: the attempts for jobs that don't set `tries`.
DEFAULT_TRIES_SETTING = "fiction_default_tries"
# App setting holding `queue:work --timeout`: the time limit of jobs that don't set `timeout`
# (0: none). Middleware locks expire after it.
DEFAULT_TIMEOUT_SETTING = "fiction_default_timeout"
# App setting holding the name of the connection the app points at, recorded with failures.
CONNECTION_SETTING = "fiction_connection"


def hard_time_limit(soft_time_limit: int) -> int:
    return soft_time_limit + HARD_TIME_LIMIT_GRACE


def configure_celery(app: Celery) -> None:
    """Apply Fiction Kit's settings to the project's Celery app. Call it in ``celery.py``
    after loading the project's own Celery settings, so these take precedence.

    Forces JSON and, unless the default connection is ``sync``, points the app at the default
    connection's broker, queue and (for Redis) ``visibility_timeout``.
    """
    app.conf.update(JSON_ONLY)
    default = conf.get_config().queue.connection()
    if default.driver == "sync":
        # Jobs never reach a broker, so the project's broker settings stay as they are.
        return
    apply_connection(app, default)


def apply_connection(app: Celery, connection: ConnectionConfig) -> None:
    """Point ``app`` at a broker connection's URL, queue and transport options, and remember
    the connection's name."""
    if connection.url is None:
        raise ValueError(f"Connection {connection.name!r} uses the sync driver: it has no broker.")
    app.conf.update(
        broker_url=connection.url,
        task_default_queue=connection.queue,
        broker_transport_options={
            **app.conf.broker_transport_options,
            **connection.transport_options(),
        },
        **{CONNECTION_SETTING: connection.name},
    )

"""Celery settings Fiction Kit relies on, applied to the project's own Celery app."""

from collections.abc import Mapping
from types import MappingProxyType

from celery import Celery

# Module import, not `from fiction_kit.conf import get_config`: conf imports this package's
# config module, so a name import here would be circular.
from fiction_kit import conf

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


def configure_celery(app: Celery) -> None:
    """Apply Fiction Kit's settings to the project's Celery app. Call it in ``celery.py``
    after loading the project's own Celery settings, so these take precedence.

    Forces JSON and, unless the default connection is ``sync``, points the app at the default
    connection's broker, queue and (for Redis) ``visibility_timeout``.
    """
    app.conf.update(JSON_ONLY)
    default = conf.get_config().queue.connection()
    if default.url is None:
        # sync: jobs never reach a broker, so the project's broker settings stay as they are.
        return
    app.conf.update(
        broker_url=default.url,
        task_default_queue=default.queue,
        broker_transport_options={
            **app.conf.broker_transport_options,
            **default.transport_options(),
        },
    )

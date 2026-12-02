from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from fiction_kit.conf import get_config
from fiction_kit.queue.config import ConnectionConfig, FailedConfig, FailedDriver, QueueConfig

REDIS_URL = "redis://:topsecret@localhost:6379/0"
AMQP_URL = "amqp://guest:topsecret@localhost:5672//"


def queue_config(queue: object) -> QueueConfig:
    with override_settings(FICTION={"queue": queue}):
        return get_config().queue


def test_no_queue_config_means_one_sync_connection() -> None:
    config = get_config().queue

    assert config.default == "sync"
    assert config.connections == {
        "sync": ConnectionConfig(
            name="sync", driver="sync", url=None, queue="default", retry_after=None
        )
    }


def test_a_full_config_is_parsed() -> None:
    config = queue_config(
        {
            "default": "redis",
            "connections": {
                "redis": {
                    "driver": "redis",
                    "url": REDIS_URL,
                    "queue": "high",
                    "retry_after": 7200,
                },
                "rabbitmq": {"driver": "rabbitmq", "url": AMQP_URL},
                "inline": {"driver": "sync"},
            },
        }
    )

    assert config.default == "redis"
    assert config.connections["redis"] == ConnectionConfig(
        name="redis", driver="redis", url=REDIS_URL, queue="high", retry_after=7200
    )
    assert config.connections["rabbitmq"] == ConnectionConfig(
        name="rabbitmq", driver="rabbitmq", url=AMQP_URL, queue="default", retry_after=None
    )
    assert config.connections["inline"].driver == "sync"


def test_redis_retry_after_defaults_to_celerys_visibility_timeout() -> None:
    config = queue_config(
        {"default": "redis", "connections": {"redis": {"driver": "redis", "url": REDIS_URL}}}
    )

    assert config.connections["redis"].retry_after == 3600


@pytest.mark.parametrize("url", ["redis://localhost", "rediss://localhost:6380/1"])
def test_redis_accepts_plain_and_tls_urls(url: str) -> None:
    config = queue_config({"default": "r", "connections": {"r": {"driver": "redis", "url": url}}})

    assert config.connections["r"].url == url


@pytest.mark.parametrize("url", ["amqp://localhost//", "amqps://localhost:5671//"])
def test_rabbitmq_accepts_plain_and_tls_urls(url: str) -> None:
    config = queue_config(
        {"default": "q", "connections": {"q": {"driver": "rabbitmq", "url": url}}}
    )

    assert config.connections["q"].url == url


def test_connection_returns_the_default_or_a_named_connection() -> None:
    config = queue_config(
        {
            "default": "redis",
            "connections": {
                "redis": {"driver": "redis", "url": REDIS_URL},
                "inline": {"driver": "sync"},
            },
        }
    )

    assert config.connection().name == "redis"
    assert config.connection(None).name == "redis"
    assert config.connection("inline").name == "inline"


def test_an_unknown_connection_name_is_rejected_with_a_suggestion() -> None:
    config = queue_config({"default": "redis", "connections": {"redis": {"driver": "sync"}}})

    with pytest.raises(
        ValueError, match=r"Unknown queue connection 'rediss'\. Did you mean 'redis'"
    ):
        config.connection("rediss")


def test_the_parsed_config_is_read_only() -> None:
    config = queue_config({"default": "s", "connections": {"s": {"driver": "sync"}}})

    with pytest.raises(TypeError):
        config.connections["x"] = config.connections["s"]  # type: ignore[index]  # the guard under test


@pytest.mark.parametrize(
    ("queue", "message"),
    [
        pytest.param(
            {"defualt": "sync"},
            r"Unknown key 'defualt' in FICTION\['queue'\]\. Did you mean 'default'",
            id="misspelled-key",
        ),
        pytest.param(
            {"connections": {"s": {"driver": "sync"}}},
            r"FICTION\['queue'\] needs a 'default' connection",
            id="no-default",
        ),
        pytest.param(
            {"default": "redis", "connections": {"sync": {"driver": "sync"}}},
            r"FICTION\['queue'\]\['default'\] doesn't name a connection\. "
            r"Defined connections: sync\.",
            id="default-not-defined",
        ),
        pytest.param(
            {"default": 5, "connections": {}},
            r"FICTION\['queue'\]\['default'\] must be a str",
            id="default-not-str",
        ),
        pytest.param(
            {"default": "s", "connections": []},
            r"FICTION\['queue'\]\['connections'\] must be a dict",
            id="connections-not-dict",
        ),
        pytest.param(
            {"default": "s", "connections": {"s": "sync"}},
            r"FICTION\['queue'\]\['connections'\]\['s'\] must be a dict",
            id="connection-not-dict",
        ),
        pytest.param(
            {"default": "", "connections": {"": {"driver": "sync"}}},
            r"Connection names in FICTION\['queue'\]\['connections'\] must be non-empty str",
            id="empty-name",
        ),
        pytest.param(
            {"default": "s", "connections": {"s": {}}}, r"\['s'\] needs a 'driver'", id="no-driver"
        ),
        pytest.param(
            {"default": "s", "connections": {"s": {"driver": "database"}}},
            r"\['s'\]\['driver'\] must be one of: redis, rabbitmq, sync",
            id="unknown-driver",
        ),
        pytest.param(
            {"default": "s", "connections": {"s": {"driver": "sync", "url": "redis://x"}}},
            r"Unknown key 'url' in FICTION\['queue'\]\['connections'\]\['s'\]",
            id="sync-with-url",
        ),
        pytest.param(
            {"default": "r", "connections": {"r": {"driver": "redis"}}},
            r"\['r'\] needs a 'url'",
            id="redis-without-url",
        ),
        pytest.param(
            {"default": "r", "connections": {"r": {"driver": "redis", "url": 5}}},
            r"\['r'\]\['url'\] must be a str",
            id="url-not-str",
        ),
        pytest.param(
            {"default": "r", "connections": {"r": {"driver": "redis", "url": AMQP_URL}}},
            r"\['r'\]\['url'\] must start with redis:// or rediss://",
            id="redis-with-amqp-url",
        ),
        pytest.param(
            {"default": "q", "connections": {"q": {"driver": "rabbitmq", "url": REDIS_URL}}},
            r"\['q'\]\['url'\] must start with amqp:// or amqps://",
            id="rabbitmq-with-redis-url",
        ),
        pytest.param(
            {
                "default": "q",
                "connections": {"q": {"driver": "rabbitmq", "url": AMQP_URL, "retry_after": 60}},
            },
            r"Unknown key 'retry_after' in FICTION\['queue'\]\['connections'\]\['q'\]",
            id="rabbitmq-with-retry-after",
        ),
        pytest.param(
            {
                "default": "r",
                "connections": {"r": {"driver": "redis", "url": REDIS_URL, "retry_after": 0}},
            },
            r"\['retry_after'\] must be a positive int",
            id="retry-after-zero",
        ),
        pytest.param(
            {
                "default": "r",
                "connections": {"r": {"driver": "redis", "url": REDIS_URL, "retry_after": True}},
            },
            r"\['retry_after'\] must be a positive int",
            id="retry-after-bool",
        ),
        pytest.param(
            {
                "default": "r",
                "connections": {"r": {"driver": "redis", "url": REDIS_URL, "queue": ""}},
            },
            r"\['queue'\] must be a non-empty str",
            id="empty-queue",
        ),
        pytest.param(
            {
                "default": "r",
                "connections": {"r": {"driver": "redis", "url": REDIS_URL, "queue": 1}},
            },
            r"\['queue'\] must be a non-empty str",
            id="queue-not-str",
        ),
        pytest.param(
            {"default": "s", "connections": {"s": {"driver": "sync"}}, "failed": "database"},
            r"FICTION\['queue'\]\['failed'\] must be a dict",
            id="failed-not-dict",
        ),
        pytest.param(
            {"default": "s", "connections": {"s": {"driver": "sync"}}, "failed": {}},
            r"FICTION\['queue'\]\['failed'\] needs a 'driver'",
            id="failed-without-driver",
        ),
        pytest.param(
            {
                "default": "s",
                "connections": {"s": {"driver": "sync"}},
                "failed": {"driver": "file"},
            },
            r"FICTION\['queue'\]\['failed'\]\['driver'\] must be one of: database, null",
            id="failed-unknown-driver",
        ),
        pytest.param(
            {
                "default": "s",
                "connections": {"s": {"driver": "sync"}},
                "failed": {"driver": "database", "table": "x"},
            },
            r"Unknown key 'table' in FICTION\['queue'\]\['failed'\]",
            id="failed-unknown-key",
        ),
    ],
)
def test_invalid_queue_config_is_rejected(queue: Any, message: str) -> None:
    with pytest.raises(ImproperlyConfigured, match=message):
        queue_config(queue)


@pytest.mark.parametrize(
    "queue",
    [
        {"default": "r", "connections": {"r": {"driver": "redis", "url": "http://:topsecret@h"}}},
        {"default": "r", "connections": {"r": {"driver": "redis", "url": REDIS_URL, "queue": 7}}},
        {"default": "topsecret", "connections": {}},
        {"default": "r", "connections": {"r": {"driver": "topsecret"}}},
    ],
)
def test_errors_never_include_configured_values(queue: Any) -> None:
    with pytest.raises(ImproperlyConfigured) as error:
        queue_config(queue)

    assert "topsecret" not in str(error.value)


def test_celery_app_defaults_to_none() -> None:
    assert get_config().queue.celery_app is None
    assert (
        queue_config({"default": "s", "connections": {"s": {"driver": "sync"}}}).celery_app is None
    )


def test_celery_app_path_is_kept_without_importing_it() -> None:
    config = queue_config(
        {
            "default": "s",
            "celery_app": "no.such.module:app",
            "connections": {"s": {"driver": "sync"}},
        }
    )

    assert config.celery_app == "no.such.module:app"


@pytest.mark.parametrize("celery_app", ["proj.celery", "topsecret:", 5, ""])
def test_a_malformed_celery_app_path_is_rejected(celery_app: object) -> None:
    with pytest.raises(
        ImproperlyConfigured,
        match=r"FICTION\['queue'\]\['celery_app'\] must be a 'module:attribute' path",
    ) as error:
        queue_config(
            {"default": "s", "celery_app": celery_app, "connections": {"s": {"driver": "sync"}}}
        )

    assert "topsecret" not in str(error.value)


def test_failed_jobs_are_recorded_in_the_database_by_default() -> None:
    sync_only = {"default": "s", "connections": {"s": {"driver": "sync"}}}

    assert get_config().queue.failed == FailedConfig(driver="database")
    assert queue_config(sync_only).failed == FailedConfig(driver="database")


@pytest.mark.parametrize("driver", ["database", "null"])
def test_the_failed_jobs_driver_can_be_chosen(driver: FailedDriver) -> None:
    config = queue_config(
        {"default": "s", "connections": {"s": {"driver": "sync"}}, "failed": {"driver": driver}}
    )

    assert config.failed == FailedConfig(driver=driver)

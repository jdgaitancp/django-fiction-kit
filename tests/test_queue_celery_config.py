from collections.abc import Iterator

import pytest
from celery import Celery
from django.test import override_settings

from fiction_kit.queue import configure_celery
from fiction_kit.queue.celery_config import (
    CONNECTION_SETTING,
    HARD_TIME_LIMIT_GRACE,
    apply_connection,
    hard_time_limit,
)
from fiction_kit.queue.config import ConnectionConfig

REDIS_URL = "redis://localhost:6379/3"


@pytest.fixture
def app() -> Iterator[Celery]:
    celery_app = Celery("fiction-kit-configure", set_as_current=False)
    yield celery_app
    celery_app.close()


def test_configure_celery_forces_json(app: Celery) -> None:
    app.conf.update(accept_content=["json", "pickle"])

    configure_celery(app)

    assert app.conf.task_serializer == "json"
    assert app.conf.result_serializer == "json"
    assert app.conf.accept_content == ["json"]
    assert app.conf.result_accept_content == ["json"]


@override_settings(
    FICTION={
        "queue": {
            "default": "redis",
            "connections": {
                "redis": {"driver": "redis", "url": REDIS_URL, "queue": "high", "retry_after": 900}
            },
        }
    }
)
def test_configure_celery_points_the_app_at_the_default_connection(app: Celery) -> None:
    app.conf.update(broker_transport_options={"max_retries": 3})

    configure_celery(app)

    assert app.conf.broker_url == REDIS_URL
    assert app.conf.task_default_queue == "high"
    # Existing transport options are kept; visibility_timeout comes from retry_after.
    assert app.conf.broker_transport_options == {"max_retries": 3, "visibility_timeout": 900}


@override_settings(
    FICTION={
        "queue": {
            "default": "rabbitmq",
            "connections": {"rabbitmq": {"driver": "rabbitmq", "url": "amqp://localhost//"}},
        }
    }
)
def test_configure_celery_sets_no_visibility_timeout_for_rabbitmq(app: Celery) -> None:
    configure_celery(app)

    assert app.conf.broker_url == "amqp://localhost//"
    assert "visibility_timeout" not in app.conf.broker_transport_options


def test_a_sync_default_leaves_the_broker_alone(app: Celery) -> None:
    app.conf.update(broker_url="redis://project-choice/0")

    configure_celery(app)

    assert app.conf.broker_url == "redis://project-choice/0"
    assert app.conf.accept_content == ["json"]


def test_the_hard_time_limit_follows_the_soft_one_after_a_grace_period() -> None:
    assert hard_time_limit(60) == 60 + HARD_TIME_LIMIT_GRACE == 65


def test_apply_connection_points_the_app_at_a_broker_connection(app: Celery) -> None:
    connection = ConnectionConfig("r", "redis", REDIS_URL, "high", retry_after=120)

    apply_connection(app, connection)

    assert app.conf.broker_url == REDIS_URL
    assert app.conf.task_default_queue == "high"
    assert app.conf.broker_transport_options == {"visibility_timeout": 120}
    # Recorded with the app's failed jobs.
    assert app.conf[CONNECTION_SETTING] == "r"


def test_apply_connection_rejects_the_sync_driver(app: Celery) -> None:
    sync = ConnectionConfig("s", "sync", None, "default", retry_after=None)

    with pytest.raises(ValueError, match="sync"):
        apply_connection(app, sync)

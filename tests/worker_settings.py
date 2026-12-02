"""Settings for the worker process started by the queue:work end-to-end test."""

import os

from tests.settings import *  # noqa: F403  # the test settings, plus a Redis queue below

WORKER_QUEUE = "fiction-kit-worker-test"

FICTION = {
    "queue": {
        "default": "redis",
        "celery_app": "tests.celery_app:app",
        "connections": {
            "redis": {"driver": "redis", "url": os.environ["REDIS_URL"], "queue": WORKER_QUEUE}
        },
    }
}

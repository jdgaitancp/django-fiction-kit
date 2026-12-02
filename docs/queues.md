# Queues

> **In progress for 0.1.0** (Sprints 1–2 in the [build plan](PLAN.md)). The `Job` class,
> connections and the Celery setup exist. Dispatching, workers, retries and failed jobs are
> still being built.

## Setting up Celery

Fiction Kit doesn't create a Celery app: your project keeps its own, and every job runs
through one task, `fiction_kit.run_job`. Call `configure_celery()` after loading your Celery
settings:

```python
# proj/celery.py
import os

from celery import Celery

from fiction_kit.queue import configure_celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "proj.settings")

app = Celery("proj")
app.config_from_object("django.conf:settings", namespace="CELERY")
configure_celery(app)
app.autodiscover_tasks()
```

`configure_celery()`:

- forces JSON for messages and results, and refuses any other content type, pickle included;
- points the app at your default connection's broker URL and queue (unless it's `sync`), and
  sets Redis's `visibility_timeout` from `retry_after`.

It overrides `CELERY_BROKER_URL` and the serializer settings, so `FICTION["queue"]` is the
one place to configure them. Connections are described in
[Configuration](configuration.md#queue). A job sent to a connection other than the default
opens its own broker connection for each dispatch.

## Writing a job

A job is a subclass of `fiction_kit.queue.Job` with a `handle()` method. Store what it needs
as instance attributes:

```python
from fiction_kit.queue import Job


class ProcessPodcast(Job):
    tries = 3
    backoff = [10, 60]

    def __init__(self, podcast: Podcast) -> None:
        self.podcast = podcast

    def handle(self) -> None: ...  # do the work

    def failed(
        self, exc: BaseException
    ) -> None: ...  # notify someone; called once the job has failed for good
```

The job's attributes are stored in a signed JSON payload. When a worker runs the job, it
rebuilds it **without calling `__init__` again** and restores the attributes. Models are
stored as references and loaded fresh from the database. Only the values listed in
[Payloads and security](payloads.md) can be stored, and the job class itself must be
defined at module level.

## Options

Set options as class attributes. An instance can override one, e.g. `self.queue = "audio"`
in `__init__`.

| Option | Default | Meaning |
|---|---|---|
| `tries` | `None` | Total attempts, counting the first. `0` retries forever. `None` uses the worker's `--tries`. |
| `backoff` | `0` | Seconds before a retry, or a list with one value per retry (the last one repeats). |
| `timeout` | `None` | Seconds one attempt may run. `None` uses the worker's `--timeout`. |
| `max_exceptions` | `None` | Attempts that may end in an unhandled exception before the job fails. |
| `queue` | `None` | Queue name. `None` uses the connection's default queue. |
| `connection` | `None` | Connection name from `FICTION["queue"]["connections"]`. `None` uses the default. |
| `after_commit` | `True` | Send the job only after the surrounding database transaction commits. |

To stop retrying after a deadline, override `retry_until()`. It is evaluated when the job is
dispatched:

```python
from datetime import datetime, timedelta
from django.utils import timezone


class SyncInventory(Job):
    def retry_until(self) -> datetime | None:
        return timezone.now() + timedelta(minutes=10)
```

Invalid options, such as `tries = -1` or `backoff = []`, raise `TypeError` or `ValueError`
when the class is defined, so mistakes show up at import time rather than in a worker.

## Failures

If `handle()` raises an exception, the worker calls `failed(exc)` and then re-raises the
exception. If `failed()` itself raises, that error is logged on the `fiction_kit.queue`
logger, and the job's original exception is the one reported.

## Coming next

`dispatch()` with `on_queue()`, `delay()` and `after_commit()`, retries and backoff,
`queue:work`, failed jobs with `queue:failed` / `queue:retry`, unique jobs, job middleware,
`Bus.chain()` and `Queue.fake()`. See [Coming from Laravel](coming-from-laravel.md) for the
planned API shape.

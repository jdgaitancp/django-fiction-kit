# Queues

> **In progress for 0.1.0** (Sprints 1–2 in the [build plan](PLAN.md)). The `Job` class
> exists. Dispatching, workers, retries and failed jobs are still being built.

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

    def handle(self) -> None:
        ...  # do the work

    def failed(self, exc: BaseException) -> None:
        ...  # notify someone; called once the job has failed for good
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

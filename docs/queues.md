# Queues

> **In progress for 0.1.0** (Sprints 1–2 in the [build plan](PLAN.md)). Jobs, dispatching
> (including after-commit), retries, timeouts, connections, the Celery setup, `queue:work`,
> failed jobs (table and commands), job middleware and unique jobs exist. Chains and fakes
> come later in Sprint 2.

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

## Running the worker

Point `FICTION["queue"]["celery_app"]` at your Celery app (see
[Configuration](configuration.md#queue)), then:

```text
python manage.py fiction queue:work
python manage.py fiction queue:work rabbitmq --queue=high,default --concurrency=4
```

`queue:work` loads your Celery app, applies the connection's broker settings and JSON-only
content, and runs a Celery worker in the same process. Stop it with `SIGTERM` (or Ctrl-C):
Celery finishes the jobs in progress, then exits.

| Laravel | Fiction Kit | Default | Celery equivalent |
|---|---|---|---|
| `connection` argument | same | the default connection | The connection's broker URL. A `sync` connection needs no worker and is refused. |
| `--queue=high,default` | same | the connection's queue | `--queues`; earlier queues aren't strictly prioritised as in Laravel. |
| (none) | `--concurrency=N` | one process per CPU | `--concurrency`. Laravel runs one job at a time per worker. |
| `--timeout=60` | same, `0` for none | 60 | `--soft-time-limit`, and `--time-limit` 5 s later. A job's own `timeout` takes precedence. |
| `--tries=1` | same, `0` retries forever | 1 | Used for jobs that don't set `tries`. |
| `--max-jobs=N` | same | no limit | `--max-tasks-per-child`: a process is **replaced** after N jobs; the worker keeps running. |

Not supported, because Celery manages its workers differently:

| Laravel flag | Instead |
|---|---|
| `--once`, `--stop-when-empty` | Not available; Celery workers run until stopped. |
| `--sleep` | Celery waits for messages from the broker instead of polling. |
| `--memory` | Use Celery's `--max-memory-per-child` with `celery worker` directly. |
| `--backoff` | Set `backoff` on the job. |
| `--rest`, `--force`, `--name` | Not available. |

The worker logs at `INFO`. Django's `--verbosity` doesn't change it.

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

## Generating a job

```text
python manage.py fiction make:job ProcessPodcast --app=podcasts
```

This creates `podcasts/jobs/process_podcast.py` with a `ProcessPodcast` job to fill in (and
`podcasts/jobs/__init__.py` if it's missing). Import it from
`podcasts.jobs.process_podcast`.

- `--app` is required: Django has no single `app/` folder like Laravel. Use the app's label.
- The name must be PascalCase. The file name is its snake_case form.
- An existing file is never overwritten unless you pass `--force`.
- If the app already has a `jobs.py` module, move it into a `jobs/` package first; a module
  and a package with the same name would make imports ambiguous.

## Options

Set options as class attributes. An instance can override one, e.g. `self.queue = "audio"`
in `__init__`.

| Option | Default | Meaning |
|---|---|---|
| `tries` | `None` | Total attempts, counting the first. `0` retries forever. `None` uses the worker's `--tries` (default 1). |
| `backoff` | `0` | Seconds before a retry, or a list with one value per retry (the last one repeats). |
| `timeout` | `None` | Seconds one attempt may run. `None` uses the worker's `--timeout` (default 60). |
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

## Dispatching

Set any options, then call `dispatch()` last:

```python
ProcessPodcast(podcast).dispatch()
ProcessPodcast(podcast).on_queue("audio").dispatch()
ProcessPodcast(podcast).on_connection("rabbitmq").delay(60).dispatch()
ProcessPodcast(podcast).dispatch_if(user.is_premium)
ProcessPodcast(podcast).dispatch_unless(podcast.is_processed)
ProcessPodcast(podcast).dispatch_sync()
```

| Method | Effect |
|---|---|
| `on_queue(name)` | Sets `job.queue`. |
| `on_connection(name)` | Sets `job.connection`. An unknown name raises `ValueError` at dispatch. |
| `delay(delay)` | Runs the job no sooner than `delay`: seconds, a `timedelta`, or a `datetime`. |
| `before_commit()` / `after_commit()` | Sets `job.after_commit`. `Job` has only `before_commit()`, because `after_commit` is the option's name. Both work after any other option. |
| `dispatch()` | Sends the job to its connection, or the default one. Returns `False` if it's a [unique job](#unique-jobs) already queued, else `True`. |
| `dispatch_if(condition)` / `dispatch_unless(condition)` | Dispatches only when `condition` is true / false. Returns what `dispatch()` returns, or `False` if it didn't dispatch. |
| `dispatch_sync()` | Runs the job now, in this process, whatever its connection. |

Unlike Laravel, `dispatch()` must come **last**: Laravel sends a job when its
`PendingDispatch` object is destroyed, and Python has no reliable equivalent.

Good to know:

- `dispatch()` checks the job's options again, so a bad `self.tries = -1` set in `__init__`
  fails here instead of in a worker.
- `delay()` rejects negative and non-finite values, and naive datetimes while `USE_TZ` is on.
  The `sync` connection ignores delays, as Laravel's does.
- `dispatch_sync()` sends the job through the same signed payload as a worker, so a job
  behaves the same whether it runs inline or queued: models are re-fetched and attributes
  must be serializable.
- Don't give a job an attribute named like a `Job` method, e.g. `self.delay = 5`. It would
  hide the method, so dispatching raises `TypeError`.
- Celery monitoring tools (Flower, events) show the job's class path, such as
  `myapp.jobs:ProcessPodcast`, instead of the shared `fiction_kit.run_job` task.

## Dispatching after the transaction commits

By default, a job dispatched inside a database transaction is sent only **once the
transaction commits**, so a worker never picks up a job for a row it can't see yet. If the
transaction rolls back, the job is never sent:

```python
with transaction.atomic():
    podcast = Podcast.objects.create(...)
    ProcessPodcast(podcast).dispatch()  # sent when the block commits
```

- Outside a transaction, the job is sent immediately.
- A savepoint (nested `atomic()`) that rolls back drops only the jobs dispatched inside it.
- The job's options and payload are checked, and the job captured, when you call
  `dispatch()`. Errors raise there, not at commit time, and changes to the job after
  `dispatch()` aren't sent.
- If sending fails after the commit (say the broker is down), the error is raised as the
  `atomic` block exits, as in Laravel. The data is already committed by then.
- This applies to the `sync` connection too: it runs the job after the commit.
- `dispatch_sync()` always runs immediately.
- Transactions are tracked on the `default` database. A job dispatched inside
  `atomic(using="other")` alone is sent immediately.

To send immediately even inside a transaction, opt out per class or per dispatch:

```python
class ClearCache(Job):
    after_commit = False


ProcessPodcast(podcast).before_commit().dispatch()
```

## Retries and failures

When `handle()` raises, the worker decides whether to try again:

1. If the job has attempts left, it is retried after its `backoff`. With
   `backoff = [1, 5, 10]`, the second attempt waits 1 s, the third 5 s, and every later one
   10 s.
2. Otherwise the job has **failed**: the worker records it in the
   [failed-jobs table](#failed-jobs), calls `failed(exc)`, then re-raises `exc`.

How many attempts a job gets:

- `tries`: total attempts, counting the first. `tries = 0` retries forever. `None` uses the
  worker's `--tries`, which defaults to 1 (no retries).
- `max_exceptions`: a second cap. The lower of the two wins.
- `retry_until()`: a deadline. When it returns a datetime, **`tries` is ignored**, as in
  Laravel: the job is retried until the deadline (still capped by `max_exceptions`). A retry
  that would start after the deadline doesn't happen; the job fails instead. A job that
  reaches a worker after its deadline fails with `fiction_kit.queue.execution.JobDeadlinePassed`
  without running.

```python
class SyncInventory(Job):
    backoff = [10, 60]
    max_exceptions = 5

    def retry_until(self) -> datetime | None:
        return timezone.now() + timedelta(minutes=30)
```

### Timeouts

`timeout` limits one attempt. When it passes, Celery raises
`celery.exceptions.SoftTimeLimitExceeded` inside `handle()`. That's an ordinary failure, so
the job is retried or fails as above. If the job catches and ignores it, the worker kills the
process 5 seconds later; a job killed that way doesn't get its `failed()` call.

Time limits need Celery's prefork pool (the default) on Unix. The sync connection and
`dispatch_sync()` ignore them.

### Sync jobs aren't retried

The sync connection and `dispatch_sync()` run a job once: on an exception, the job is
recorded as failed, `failed()` runs and the exception reaches your code, as with Laravel's
sync driver.

### When `failed()` raises

If `failed()` itself raises, that error is logged on the `fiction_kit.queue` logger, and the
job's original exception is the one reported.

## Failed jobs

A job that fails for good is stored in the `fiction_failed_jobs` table, like Laravel's
`failed_jobs`. Run `python manage.py migrate` to create it. The row is written **before**
`failed()` runs.

| Column | Holds |
|---|---|
| `id` | A UUID |
| `connection`, `queue` | Where the job ran from, so a retry can send it back there |
| `payload` | The signed message exactly as received |
| `exception` | The exception's class, message and traceback |
| `failed_at` | When it failed |

What gets recorded:

- **Worker jobs** that run out of attempts or pass their `retry_until()` deadline. The queue
  is the one the message was delivered on. The connection is the one `configure_celery()` or
  `queue:work` pointed the app at.
- **Sync jobs**, on the sync connection or through `dispatch_sync()`. `dispatch_sync()`
  records the connection and queue the job would have been sent to. Caveat: a sync job that
  runs inside `transaction.atomic()` (`dispatch_sync()`, or `before_commit()`) writes its row
  in that transaction. When the error rolls the transaction back, the row goes too. With
  `after_commit` (the default) the job runs after the commit, so its row is kept.
- **Messages that can't be run**: a forged or tampered token, or a payload naming a job
  that no longer exists. The message is stored as received (as JSON text if it isn't a
  string) and nothing in it is run. Retrying such a row can't work, so `queue:retry` refuses
  it. Anyone who can write to your broker can add such rows, so keep the broker private and
  prune the table with `queue:prune-failed`.

Not recorded: attempts that will be retried, and jobs the worker kills at their hard time
limit (see [Timeouts](#timeouts)). With late acks, the broker redelivers those.

If the row can't be written (for example, migrations haven't run), the error is logged on
the `fiction_kit.queue` logger and the job fails as usual.

To record nothing, set `FICTION["queue"]["failed"] = {"driver": "null"}`.

> **Personal data:** `payload` holds the job's attributes, which can include personal data,
> readable as JSON. Treat the table like the rest of your user data. Fiction Kit never logs
> or prints payloads, and `str(failed_job)` shows only the id, connection and queue.

### Managing failed jobs

```text
python manage.py fiction queue:failed                      # list, newest first
python manage.py fiction queue:retry 5f0c…  9a1b…          # retry these
python manage.py fiction queue:retry all                   # retry every failed job
python manage.py fiction queue:retry --queue=emails        # retry every failed job of a queue
python manage.py fiction queue:forget 5f0c…                # delete one
python manage.py fiction queue:flush                       # delete all (asks first; --force skips)
python manage.py fiction queue:prune-failed --hours=48     # delete those older than 48 hours
```

- `queue:failed` shows when each job failed, its ID, `connection@queue` and job class. It
  never prints the payload. A row whose payload isn't a validly signed job shows
  `(invalid payload)`.
- `queue:retry` sends each job back to the connection and queue it failed on, oldest
  failure first, then deletes its row. Like Laravel, the job starts over: attempts reset and
  `retry_until()` is evaluated again, so a job that missed its deadline gets a new one.
  IDs and `--queue` can be combined.
- A row is kept, and the command exits with an error, when it can't be retried: its payload
  is forged or unrunnable (for example, a model it references was deleted), its connection
  no longer exists, or sending fails. For a row on a `sync` connection, retrying runs the job
  now; if it fails again, its original row is kept and no second row is added.
- `queue:flush` asks for confirmation and deletes nothing without an explicit `y`, including
  when there's no terminal to answer (cron, CI). Pass `--force` to skip the question.
- Schedule `queue:prune-failed` to keep the table small. It defaults to 24 hours, like
  Laravel.

## Job middleware

Like Laravel, a job can run through middleware on every attempt. List it in `middleware()`,
outermost first:

```python
from fiction_kit.queue import Job
from fiction_kit.queue.middleware import RateLimited, WithoutOverlapping


class SyncInventory(Job):
    tries = 0  # releases count as attempts; see below

    def __init__(self, store: Store) -> None:
        self.store = store

    def middleware(self):
        return [WithoutOverlapping(self.store.pk).release_after(30), RateLimited("inventory")]

    def handle(self) -> None: ...
```

`middleware()` runs on the worker, so middleware isn't stored in the payload. A middleware is
any object with `handle(job, next_)`: call `next_(job)` to continue, return without calling it
to skip the job (it isn't recorded as failed), or call `job.release(delay)`. An exception in a
middleware is the job's exception.

### Releasing a job

`self.release(delay=0)` (in `handle()` or a middleware) ends the attempt and puts the job back
on its queue after `delay` seconds or a `timedelta`.

- **A release counts as an attempt**, like Laravel. A job with `tries = 3` that's released
  three times fails with `fiction_kit.queue.execution.MaxAttemptsExceeded`. With the worker's
  default of one try, the first release fails the job. For jobs that may wait, set
  `tries = 0` with a `retry_until()` deadline, or a higher `tries`.
- **A release isn't an exception:** `max_exceptions` counts only attempts that raised.
- A release that would start after the job's `retry_until()` deadline fails it with
  `JobDeadlinePassed`.
- A job running synchronously (sync connection or `dispatch_sync()`) has no queue to go back
  to: `release()` raises `fiction_kit.queue.execution.JobReleased` to the caller. It isn't
  recorded as failed.

### Preventing overlaps

`WithoutOverlapping(key)` runs at most one job per key at a time. An overlapping job is
released at once, or after `release_after(seconds)`; with `dont_release()` it's dropped.

- The lock is per job class; `shared()` shares it across classes using the same key.
- It expires after the attempt's time limit (the job's `timeout`, or `queue:work --timeout`)
  plus 5 seconds, so a crashed worker can't hold it forever. `expire_after(seconds)` sets it
  explicitly. With no time limit at all, it never expires. (Laravel's never expires unless
  you set it.)
- Only the worker that took a lock frees it. Django's cache has no atomic compare-and-delete,
  so there's a tiny window in which an expired lock taken over by another worker could be
  freed; the expiry bounds it.

### Rate limiting

Define named limiters once, for example in your `AppConfig.ready()`:

```python
from fiction_kit.rate_limiting import Limit, rate_limiter

rate_limiter.define("inventory", lambda job: Limit.per_minute(10).by(job.store.pk))
rate_limiter.define("backups", lambda job: [Limit.per_hour(1), Limit.per_day(5).by("all")])
```

`Limit.per_second`, `per_minute`, `per_minutes(decay_minutes, max_attempts)`, `per_hour`,
`per_day` and `none()` mirror Laravel's. `by(key)` counts separately per key. Then use
`RateLimited("inventory")` in `middleware()`. A job over the limit is released until its
window resets, plus 3 seconds like Laravel, or dropped with `dont_release()`.

- Windows are fixed and aligned to the clock: a per-minute limit resets at each minute.
- Counting is atomic (`cache.incr`), and a blocked job doesn't use up its other limits.
- An unknown limiter name fails the job with a clear error. Laravel runs the job without a
  limit, which would let a typo silently disable it.
- Keys are hashed before they reach the cache, so `by(user.email)` is safe on any backend and
  the address isn't stored in clear text.

### The cache

Locks and counters use Django's `default` cache. **It must be shared by every worker**, for
example Redis:

```python
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": env("REDIS_CACHE_URL"),
    }
}
```

Django's default `LocMemCache` lives inside one process, so with it two workers can overlap
and each counts its own rate limit.

## Unique jobs

Mix `ShouldBeUnique` into a job to keep at most one of it queued or running per
`unique_id()`, like Laravel:

```python
from fiction_kit.queue import Job, ShouldBeUnique


class UpdateSearchIndex(ShouldBeUnique, Job):
    unique_for = 3600  # seconds; 0 (the default) means the lock never expires

    def __init__(self, product: Product) -> None:
        self.product = product

    def unique_id(self) -> str | int:
        return self.product.pk

    def handle(self) -> None: ...


UpdateSearchIndex(product).dispatch()  # True: sent
UpdateSearchIndex(product).dispatch()  # False: an identical job is already queued
```

- Two jobs are identical when they have the same class and `unique_id()`. The default
  `unique_id()` is `""`, so without one the class itself is unique.
- The lock lives in Django's `default` cache, which [must be shared](#the-cache) by every
  process that dispatches or runs jobs.
- **When it's taken:** when the job is actually sent. With `after_commit` (the default)
  that's at commit, so a rolled-back transaction never leaves a lock behind. Inside a
  transaction, `dispatch()` therefore returns `True` ("scheduled"), and a duplicate found at
  commit is skipped and logged at INFO on `fiction_kit.queue`. Outside a transaction, or with
  `before_commit()`, `dispatch()` knows at once. (Laravel takes the lock at dispatch, so a
  rollback there leaves it held.)
- **When it's freed:** once the job is done: it succeeded, its middleware skipped it, or it
  failed for good. It's kept while the job waits for a retry or after a release. If sending
  fails, the lock is freed at once.
- `ShouldBeUniqueUntilProcessing` frees the lock just before the job runs, so another one can
  be queued while it's processing.
- `unique_for` makes the lock expire even if the job never finishes. Set it: with the default
  of 0, a job lost without finishing (for example, purged from the broker) keeps its lock
  until you clear the cache. A worker crash isn't such a case: the job is redelivered and
  frees the lock when it finishes.
- Only the dispatch that took a lock frees it: its key and a random owner token are signed
  into the payload. If a lock expired and another job took it, the old job leaves it alone.
- `dispatch_sync()` ignores uniqueness, like Laravel's `dispatchSync()`.
- `queue:retry` refuses to retry a unique job while an identical one is queued; the row is
  kept, to retry later.

## Coming next

`Bus.chain()` and `Queue.fake()`. See [Coming from Laravel](coming-from-laravel.md) for the
planned API shape.

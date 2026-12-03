# ADR 0001: Celery integration

- **Status:** accepted
- **Date:** 2026-12-02
- **Sprint:** 1 (S1-01)

## Context

Fiction Kit offers Laravel's queue API (`Job`, `dispatch()`, `tries`, `backoff`, failed jobs)
but doesn't run its own worker loop: Celery does (plan decision D4). We need to decide how
Laravel-shaped jobs travel through Celery without giving up the security rules in
[Payloads and security](../payloads.md): JSON only, signed, verified before decoding.

## Decisions

### 1. One generic task, `fiction_kit.run_job`

Every job is sent as the same Celery task, `fiction_kit.run_job`, with one argument: a signed
token from `fiction_kit.signing.sign(payload, purpose="queue")`.

*Revised in S2-03.* Retries also carry an `exceptions` keyword: how many earlier attempts
raised, for `max_exceptions` (releases count as attempts but not as exceptions). It's
unsigned, because it changes between attempts while the token doesn't. `run_job` validates
it as a non-negative int and records a bad value as a failed job. Tampering with it can only
change how many retries a job gets, and anyone who can write to the broker can already drop
or replay messages.

- Job classes are **not** Celery tasks. Adding a job needs no Celery registration, and a
  broker message can only ever name one task, which Fiction Kit controls.
- `run_job` verifies the signature first (`unsign` raises `InvalidSignature` before
  parsing), then decodes. A message forged on the broker imports and runs nothing.
- `run_job` returns `None`. Nothing from the payload reaches the result backend.

### 2. JSON only, enforced twice

- `run_job` declares `serializer="json"` itself, so its messages are JSON even on an app
  with a different default.
- `fiction_kit.queue.celery_config.JSON_ONLY` sets `task_serializer`, `result_serializer`,
  `accept_content` and `result_accept_content` to JSON. The S1-05 helper applies it to the
  project's Celery app, so a worker refuses pickled messages for every task, not only ours.

### 3. The project owns the Celery app

Fiction Kit doesn't create a Celery app. `run_job` is a `shared_task`, so it attaches to
whichever app the project defines (the usual `proj/celery.py`). The Django app's `ready()`
imports `fiction_kit.queue.tasks`, because Celery's `autodiscover_tasks()` only finds
`<app>.tasks` modules, and a worker that doesn't know the task drops the message.

`configure_celery(app)` (S1-05) points the app at the default connection's broker. Jobs for
another connection are published with `send_task(..., connection=app.connection_for_write(url))`,
so one app can send to several brokers. Each worker consumes from one broker.

### 4. Payload: class path plus instance attributes

Like Laravel, which serializes a job object's properties, the payload holds the job's
importable class path and its instance `__dict__`, encoded by `fiction_kit.serialization`.
The worker rebuilds the job with `cls.__new__(cls)` and restores the attributes, without
calling `__init__` again, so constructor side effects run once.

- Every attribute must be serializable (see [Payloads and security](../payloads.md)). Models
  travel as references and are re-fetched.
- The decoded class must be a `Job` subclass. Signing already prevents forged class paths;
  this check stops a valid but unrelated path.

Built in S1-02 and S1-03.

### 5. Fiction Kit decides retries; Celery delivers them

*Revised in S1-06.* `run_job` is a bound task with `max_retries=None`, so Celery's own limit
never cuts in. Fiction Kit decides whether a failed attempt is retried, then calls
`self.retry(countdown=...)`, which re-sends the same message with the same id, queue, label
and time limits.

| Laravel | Fiction Kit |
|---|---|
| `tries = N` (counts every attempt) | Attempt = Celery's `request.retries + 1`; retried while attempt < N |
| `tries = 0` (unlimited) | Retried forever |
| `maxExceptions` | A second cap on attempts (without `release()`, every retry follows an exception) |
| `backoff = 10` or `[1, 5, 10]` | `countdown` on each retry; the last list value repeats |
| `timeout` | `soft_time_limit = timeout`, `time_limit = timeout + 5` |
| `retryUntil()` | Evaluated at dispatch, signed into the payload, checked before every attempt and retry |

`retry_until` was first mapped to Celery's `expires`. It isn't: Celery silently revokes an
expired message, so `failed()` would never run. Like Laravel, a passed deadline now fails the
job (`JobDeadlinePassed`) and calls `failed()`, and a retry that would land after the deadline
fails the job at once. As in Laravel, a deadline takes precedence over `tries`.

The soft limit raises `SoftTimeLimitExceeded` inside `handle()`, so it is an ordinary
failure: retries and `failed()` apply. The hard limit, 5 seconds later, kills a job that
ignores it; that job's `failed()` can't run.

### 6. Late acknowledgement

`run_job` uses `acks_late=True` and `reject_on_worker_lost=True`: a message is acknowledged
only once the job finishes, so a job whose worker crashes is redelivered, like Laravel's
reserved jobs.

## Consequences

- **Jobs must be idempotent.** After a worker crash, a job can run again even if its first run
  had partly completed. Laravel has the same property.
- **Redis visibility timeout.** With late acks, Redis redelivers any message that isn't
  acknowledged within `visibility_timeout` (one hour by default). That covers jobs that run
  longer, and also messages delayed with `countdown`/`eta` beyond it: both would run twice.
  The S1-05 connection helper must set `visibility_timeout` above the longest job `timeout`
  and `delay` the project uses, and the queue docs must say so. RabbitMQ doesn't have this
  issue.
- **One task name in monitoring.** Flower and Celery events show every job as
  `fiction_kit.run_job`. S1-03 may set a readable label (e.g. the job class) through
  `shadow`, which changes only how the task is displayed.
- **Celery time limits need the prefork pool on Unix.** Documented under known differences.
- **Redelivery isn't an attempt.** A job redelivered after a worker crash keeps its retry
  count, while Laravel counts each reservation as an attempt.

## Alternatives rejected

- **A Celery task per job class:** every job would need registering on the worker, and broker
  messages could name any registered task.
- **Pickle:** carries arbitrary objects without effort, but a pickled message can run code
  in the worker.
- **Fiction Kit creating its own Celery app:** projects usually already have one, and two apps
  in one process confuse `current_app`.

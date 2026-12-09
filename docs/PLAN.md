# django-fiction-kit: build plan

Laravel's Queues, Mail, Notifications, Task Scheduling and Broadcasting, rebuilt for Django
with the same concepts, class shapes and workflow, written in idiomatic Python.

- **Cadence:** 1-week sprints, 1 developer (with Claude Code). 11 sprints, Sprint 0 to Sprint 10.
- **Releases:** one minor version per feature area, `1.0.0` at the end.
- **Status legend:** `[x]` done · `[ ]` to do

## 1. Decisions

| # | Topic | Decision |
|---|---|---|
| D1 | Packaging | Standalone package. Distribution `django-fiction-kit`, import `fiction_kit`, `src/` layout, built with `uv_build` |
| D2 | Licence | MIT, published to public PyPI. Copyright David Gaitan. No email in package metadata |
| D3 | Runtime | Python 3.12+, Django 5.2 LTS / 6.0 / 6.1, PostgreSQL only (no SQLite) |
| D4 | Queue engine | Wrap **Celery**. Fiction Kit provides the Laravel API, Celery runs the work |
| D5 | Brokers | **Redis and RabbitMQ** both supported and tested in CI |
| D6 | Scheduler | Fluent Laravel-style API **compiled to Celery Beat** |
| D7 | Broadcasting | **Pusher protocol** first (Soketi, Laravel Reverb, Pusher, Ably), plus `log` and `null` drivers. Django Channels driver out of scope for 1.0 |
| D8 | Workflow | pytest TDD: failing test, then code. Coverage ≥ 90 % |
| D9 | Tooling | uv, ruff, mypy `--strict` + django-stubs, pytest-django, pytest-cov, pip-audit, GitHub Actions with SHA-pinned actions |

### Approved runtime dependencies

Each one is added **in the sprint that first uses it**, not before.

| Package | Used for | Install | Sprint |
|---|---|---|---|
| `celery` | Queue engine, Beat | core | 1 |
| `redis` | Redis broker and cache locks (via `celery[redis]`, so kombu's version bounds apply) | extra `[redis]` | 1 |
| `croniter` | Validate `.cron()` expressions, next-run times in `schedule:list` | core | 7 |
| `markdown` | Markdown mail | extra `[mail]` | 4 |
| `css-inline` | Inline CSS in HTML mail | extra `[mail]` | 4 |
| `pusher` | Pusher-protocol broadcast driver | extra `[pusher]` | 8 |
| `psycopg[binary]` | Run tests against PostgreSQL | dev | 0 |
| `pre-commit` | Git hooks adapted from the Django template | dev | 0 |
| `celery-types` | Type stubs so mypy strict covers Celery | dev | 1 |

RabbitMQ needs no extra Python package (Celery's `kombu`/`amqp` already support it).

### Dependencies still awaiting approval

Ask before adding them. Each row says which sprint needs it.

| Package / tool | Why | Sprint |
|---|---|---|
| `time-machine` (dev) | Freeze time in scheduler tests | 7 |
| Local RabbitMQ install | Run broker tests locally (Redis is already installed) | 2 |
| Local Soketi or Laravel Reverb | End-to-end broadcasting test | 9 |

## 2. Developer-facing shape

```text
python manage.py fiction queue:work --queue=high,default --concurrency=4
python manage.py fiction queue:failed | queue:retry <id|all> | queue:forget <id> | queue:flush
python manage.py fiction schedule:list | schedule:work
python manage.py fiction make:job|make:mail|make:notification|make:event <Name>
```

There is one `fiction` command with subcommands, because Django command names can't
contain colons.

```python
FICTION = {
    "queue": {"default": "redis", "connections": {...}, "failed": {...}},
    "mail": {"default": "smtp", "mailers": {...}, "from": {...}, "markdown": {...}},
    "broadcast": {"default": "pusher", "connections": {...}},
    "schedule": {"module": "config.schedule", "timezone": "America/Managua"},
}
```

Target package layout:

```text
src/fiction_kit/
  conf.py  serialization.py  apps.py
  queue/  mail/  notifications/  scheduling/  broadcasting/
  management/commands/fiction.py
  templates/fiction_kit/   migrations/
```

## 3. Definition of done (every task)

1. A failing test is written first. Success path, edge cases, invalid input and errors are covered.
2. `ruff check`, `ruff format --check`, `mypy` (strict), `pytest` (coverage ≥ 90 %), `pip-audit` and `uv build` all pass.
3. No duplicated logic. Shared pieces live in `conf.py`, `serialization.py` or a `support/` module.
4. Security impact is checked (see section 5). Docs are updated when a public API changes.
5. One Conventional Commit per task, e.g. `feat(queue): add Job.backoff`.

## 4. Sprints

### Sprint 0: Foundations
Goal: the shared core that every feature depends on.

- [x] **S0-01** Package skeleton: `pyproject.toml` (uv), `fiction_kit` app, ruff/mypy/pytest config, smoke tests, CI matrix (3 Python × 3 Django), README, MIT licence, git repo.
- [x] **S0-02** PostgreSQL test database: `tests/settings.py` reads `DATABASE_URL` (default `postgres://localhost:5432/fiction_kit`), CI gets a digest-pinned Postgres service (19 for the full matrix, plus one job on 15 with Python 3.12 / Django 5.2), plus one DB smoke test.
- [x] **S0-03** `fiction_kit.conf`: typed, validated `FICTION` settings with defaults. Invalid config raises `ImproperlyConfigured` with a clear message. The cache resets on Django's `setting_changed` signal.
  - `get_config()` returns a frozen `FictionConfig`. `FICTION` is optional (all sections default to empty).
  - Sprint 0 validates the top-level shape only: unknown keys raise, with a "did you mean" hint. Each feature sprint adds its own section schema.
  - Errors never echo setting values. Validation runs in `AppConfig.ready()`.
- [x] **S0-04** `fiction_kit.serialization`: JSON-only payload codec (`dumps` / `loads`).
  - Model instances are stored as `{"model": "app_label.Model", "pk": ...}` and re-fetched on decode (`SerializesModels`) through `_base_manager`, so default-manager filters don't hide rows.
  - datetime, date, UUID, Decimal and Enum round-trip correctly. Tuples, sets and frozensets keep their type.
  - Enums are stored as `module:Qualname` and must be module-level. Decoding imports the module, so only signed payloads may be decoded (S0-05).
  - Strict: naive datetimes (with `USE_TZ`), non-finite floats, non-`str` dict keys, the reserved `__fiction__` key and any other type raise `TypeError`.
  - A deleted model raises a typed `ModelNotFound` error (Laravel's `deleteWhenMissingModels` option comes later). Malformed payloads raise `InvalidPayload`. Error messages never include payload values.
- [x] **S0-05** Payload signing: sign and verify payloads with `django.core.signing`. Tampered payloads are rejected.
  - `fiction_kit.signing.sign(value, purpose=...)` / `unsign(token, purpose=...)`. Tokens are `<json>:<signature>` (readable, HMAC-SHA256).
  - Per-purpose salt (`fiction_kit.signing.<purpose>`), keyed by `SECRET_KEY` with `SECRET_KEY_FALLBACKS` for rotation. No expiry, no compression.
  - The signature is verified before decoding. Failures raise `InvalidSignature` (a `PayloadError`) without payload details.
- [x] **S0-06** `fiction` management command: subcommand router, `fiction list`, and a registry that other modules plug into.
  - Public API in `fiction_kit.console`: subclass `FictionCommand` (`name`, `help`, `add_arguments`, `handle`) and decorate it with `@register`.
  - Commands live in a `fiction_commands` module of any installed app and are autodiscovered (built-ins too). Registering a name twice raises `ImproperlyConfigured`.
  - `fiction list` (and a bare `fiction`) groups commands by namespace, like `php artisan`. Unknown names get a "did you mean" hint. Django options (`--settings`, `--verbosity`) go before the subcommand.
- [x] **S0-07** `docs/` skeleton: index, configuration, "Coming from Laravel" mapping page.
  - Plain Markdown (no docs tooling yet). Also covers console commands and payloads/security, plus "planned" placeholder pages for each feature.
- [x] **S0-08** Pre-commit config matching the Django template.
  - Same generic checks as the template (`pre-commit-hooks` v6.0.0, pinned by commit SHA). Its frontend hooks are dropped.
  - Ruff, ruff format and mypy run as local `uv run` hooks, so they use the versions locked in `uv.lock`, like CI.

**Done when:** config, codec and command router are tested on Postgres in CI.

### Sprint 1: Queues, core
Goal: dispatch a Laravel-style job and have a Celery worker run it.

- [x] **S1-01** Add `celery` (core) and `redis` (extra). Write a Celery integration spike, recorded in `docs/adr/0001-celery-integration.md`:
  - Every job runs through one generic task, `fiction_kit.run_job`, that receives the signed JSON payload.
  - Celery is forced to `task_serializer="json"` and `accept_content=["json"]`.
  - `run_job` returns nothing (no payload in the result backend) and uses late acks. `ready()` registers it.
- [x] **S1-02** `Job` base class:
  - Methods: `handle()`, `failed(exc)`, `retry_until()` (a method returning `datetime | None`, like Laravel's `retryUntil()`).
  - Attributes: `tries`, `backoff` (int or list), `timeout`, `max_exceptions`, `queue`, `connection`, `after_commit`. `tries` and `timeout` default to `None`, meaning the worker's `--tries` / `--timeout`.
  - Options are checked when a subclass is defined. The payload is the class path plus the instance `__dict__`, and the worker rebuilds the job without calling `__init__`.
Order: S1-05 is done before S1-03 and S1-04, because dispatch needs connections to send to.

- [x] **S1-03** `PendingDispatch`: options first, `dispatch()` last (Python has no reliable destructor to send on, unlike Laravel): `Job(...).on_queue("audio").delay(60).dispatch()`. Also `.on_connection()`, `.delay(seconds|timedelta|datetime)`, `.after_commit()` / `.before_commit()`, `dispatch_sync()`, `dispatch_if()` / `dispatch_unless()`.
  - `Job` has `before_commit()` only (`after_commit` is the option); `PendingDispatch` has both. `dispatch_sync()` goes through the signed payload like a worker.
  - Celery's `shadow` shows the job class in monitoring. Attributes that hide `Job` methods are rejected.
- [x] **S1-04** `after_commit` is on by default (`transaction.on_commit`). Tests cover rollback, meaning the job is never sent.
  - Checked and signed at `dispatch()`, sent at commit. Not `robust`: a send failure after commit raises, like Laravel. Uses the `default` database.
- [x] **S1-05** Connections: map `FICTION["queue"]["connections"]` to brokers (`redis`, `rabbitmq`, `sync`), plus a helper that configures the project's own Celery app.
  - Typed `QueueConfig` schema. No `queue` section means one `sync` connection. Redis `retry_after` maps to `visibility_timeout`, default 3600.
  - `get_connection(name)` returns a broker or sync connection. `configure_celery(app)` forces JSON and points the app at the default broker.
  - Real-worker test on Redis via `start_worker`, run in CI against a digest-pinned `redis:8.12.0` service (skipped locally without `REDIS_URL`).
- [x] **S1-06** Retry and timeout mapping:
  - `tries` and `backoff` map to Celery retries and countdown. Fiction Kit counts attempts (`max_retries=None`); `max_exceptions` caps them.
  - `timeout` maps to `soft_time_limit = timeout` / `time_limit = timeout + 5`.
  - `retry_until()` is **not** Celery `expires` (that drops jobs silently): it's signed into the payload and enforced in `run_job`, calling `failed()`. A deadline overrides `tries`, as in Laravel.
- [x] **S1-07** `fiction queue:work`: wraps `celery worker` and translates Laravel flags (`--queue`, `--concurrency`, `--timeout`, `--tries`, `--max-jobs`). Each flag Celery can't honour is documented.
  - The app comes from `FICTION["queue"]["celery_app"]`. `--timeout` defaults to 60 like Laravel; `--tries` reaches `run_job` through the `fiction_default_tries` app setting. End-to-end test runs the command in a subprocess against Redis.
- [x] **S1-08** `make:job` stub generator.
  - `make:job Name --app=<label>` writes `<app>/jobs/<snake_name>.py` from a packaged stub (`fiction_kit/stubs/job.py-tpl`). PascalCase names only, `--app` required, no overwrite without `--force`, refuses to shadow an existing `jobs.py`. The writer (`support/stubs.py`) is reusable by the other `make:*` commands.

Worker integration tests use Celery's own `celery.contrib.testing.worker.start_worker` (no extra dependency).
A digest-pinned Redis service joins CI in Sprint 1. RabbitMQ follows in S2-07.

**Done when:** a job dispatched in a test is run by a real worker on Redis, with retries and backoff following the configured timing.

### Sprint 2: Queues, reliability and testing
Goal: Laravel's failure handling, uniqueness, chains and fakes. Release **0.1.0**.

- [x] **S2-01** `fiction_failed_jobs` model and migration: UUID, connection, queue, payload, exception, failed_at. Rows are written when retries are exhausted, then `Job.failed()` is called.
  - `payload` is the signed token as received, so `queue:retry` can resend it. It may hold personal data: never logged or printed. `exception` is class, message and traceback.
  - Recorded: worker jobs out of attempts or past their deadline, sync jobs (including `dispatch_sync()`), and forged or unrunnable messages (stored as received, not retryable). The row is written in a savepoint. A write error is logged and doesn't hide the job's error.
  - The connection comes from the app (`configure_celery()` / `queue:work`), the queue from the delivery info. `FICTION["queue"]["failed"]["driver"]` is `database` (default) or `null`.
- [x] **S2-02** `queue:failed`, `queue:retry <id|all>`, `queue:forget <id>`, `queue:flush`, `queue:prune-failed --hours`.
  - Logic in `fiction_kit.queue.failed_jobs`; commands only parse and print. `queue:failed` reads the job class from verified tokens without decoding (`signing.verify`, `payload.peek_job_class`) and never prints payloads.
  - `queue:retry` takes IDs, `all` and `--queue` (no `--range`). It re-dispatches the rebuilt job (fresh `retry_until()`, attempts reset) and deletes the row in one transaction, so a failed send or a failing sync job keeps the original row. Forged or unrunnable rows and gone connections are refused. Errors while sending print only their class.
  - `queue:flush` needs a `y` (no terminal means no), or `--force`. `queue:prune-failed --hours` defaults to 24.
- [x] **S2-03** Job middleware pipeline, with `WithoutOverlapping` and `RateLimited` (backed by cache locks and counters).
  - `Job.middleware()` (called on the worker) and `Job.release(delay)`. A release counts as an attempt (Laravel), not as an exception: `max_exceptions` now counts exceptions, passed between attempts as an unsigned, validated `run_job` kwarg. A last-attempt release fails with `MaxAttemptsExceeded`; a sync release raises `JobReleased`.
  - Django's `default` cache (must be shared). `WithoutOverlapping` locks hold an owner token and expire after the attempt's time limit plus grace (`queue:work --timeout` reaches `run_job`). `RateLimited` uses named limiters (`fiction_kit.rate_limiting`), aligned fixed windows and atomic `incr`. Unknown limiter names fail the job. Cache keys are hashed.
  - ThrottlesExceptions and Skip are left for later.
- [x] **S2-04** `ShouldBeUnique` / `ShouldBeUniqueUntilProcessing` with `unique_id()` and `unique_for`.
  - Mixins in `fiction_kit.queue`. `dispatch()`, `dispatch_if()` and `dispatch_unless()` return whether the job was sent.
  - The lock is taken when the job is sent (at commit for `after_commit`): Django has no rollback hook, so this is what keeps a rollback from leaving a lock. Its key and owner token are signed into the payload (`unique_lock`); the worker frees it when the job is done, or before it runs for UntilProcessing. A failed send frees it. `unique_for = 0` never expires (Laravel).
  - `dispatch_sync()` ignores uniqueness (Laravel). `queue:retry` refuses a duplicate. Owner-tokened cache locks are shared with `WithoutOverlapping` (`support/cache_locks.py`).
- [ ] **S2-05** `Bus.chain([...])`: the next job is dispatched only after the previous one succeeds, with a `.catch()` callback.
- [ ] **S2-06** `Queue.fake()` with `assert_pushed`, `assert_pushed_on`, `assert_pushed_times`, `assert_not_pushed`, `assert_nothing_pushed` and `assert_chained`.
- [ ] **S2-07** CI service for RabbitMQ (Redis arrives in Sprint 1). Integration tests run against both brokers. *(needs local RabbitMQ approval)*
- [ ] **S2-08** Queue docs page, CHANGELOG, tag `v0.1.0`.

**Done when:** failed jobs are recorded and retryable on both brokers, and fakes cover every dispatch path.

### Sprint 3: Mail, core
Goal: Laravel `Mailable` and `Mail` on top of Django's email backends.

- [ ] **S3-01** `Mailable` with `envelope()` (from, reply_to, subject, tags, metadata), `content()` (html/text templates), `attachments()` (path, Django storage, raw data) and `headers()`.
- [ ] **S3-02** Named mailers: `FICTION["mail"]["mailers"]` maps each name to a Django email backend and its options. `Mail.mailer("ses")` selects one.
- [ ] **S3-03** `Mail.to(...).cc(...).bcc(...).send(mailable)`. Recipients can be strings, `(name, email)` tuples or any object with `email` / `route_notification_for_mail`.
- [ ] **S3-04** Queued mail: `.queue()`, `.later(delay)`, and `ShouldQueue` on a mailable. Reuses Sprint 1 jobs.
- [ ] **S3-05** `Mail.fake()` with `assert_sent`, `assert_queued`, `assert_not_sent`, `assert_sent_count` and `assert_nothing_sent`.

**Done when:** one mailable can be sent now, queued, or faked, through any configured mailer.

### Sprint 4: Mail, markdown and preview
Goal: Laravel's markdown mail. Release **0.2.0**.

- [ ] **S4-01** Add the `[mail]` extra (`markdown`, `css-inline`).
- [ ] **S4-02** Markdown mail components as templates: layout, header, footer, button, panel, table, subcopy. Plain-text alternative is generated automatically.
- [ ] **S4-03** Theme support and `fiction vendor:publish --tag=mail-theme` to copy the templates into the project.
- [ ] **S4-04** Escaping: context values are HTML-escaped before markdown rendering, and raw HTML in user data is never rendered. Tests include injection attempts.
- [ ] **S4-05** Mail preview view: refuses to serve unless `DEBUG=True`, and staff-only.
- [ ] **S4-06** `make:mail [--markdown]` stub, mail docs page, tag `v0.2.0`.

**Done when:** snapshot tests show the preview and the sent email render the same HTML and text.

### Sprint 5: Notifications, core
Goal: one notification, many channels.

- [ ] **S5-01** `Notification` base with `via()`, `should_send()`, `locale()`, `ShouldQueue`, and per-channel queues and connections.
- [ ] **S5-02** `Notifiable` model mixin: `notify()`, `notify_now()`, `route_notification_for(channel)` and `route_notification_for_<channel>()` overrides.
- [ ] **S5-03** `NotificationSender` and channel manager, with a custom channel API (any class with `send(notifiable, notification)`).
- [ ] **S5-04** Mail channel: a fluent `MailMessage` (`greeting`, `line`, `action`, `salutation`, `error()`) rendered with the Sprint 4 templates. `to_mail()` can also return a `Mailable`.
- [ ] **S5-05** `Notification.send(notifiables, ...)` and on-demand delivery with `Notification.route("mail", ...).notify(...)`.
- [ ] **S5-06** Django signals: `notification_sending`, `notification_sent`, `notification_failed`.

**Done when:** a queued notification reaches several notifiables by mail, and on-demand routing works.

### Sprint 6: Notifications, database channel and fakes
Goal: stored notifications. Release **0.3.0**.

- [ ] **S6-01** `fiction_notifications` model and migration:
  - Fields: UUID PK, notifiable content type plus `object_id` as a string (works with any PK type), `type`, `data` JSON, `read_at`, `created_at`.
  - An index on the notifiable fields plus `read_at`.
- [ ] **S6-02** Database channel built from `to_database()` / `to_array()`.
- [ ] **S6-03** Notifiable accessors `notifications`, `unread_notifications` and `read_notifications`, plus queryset `mark_as_read()` / `mark_as_unread()`. Every query is scoped to its notifiable, so one user can't read another's notifications.
- [ ] **S6-04** `Notification.fake()` with `assert_sent_to`, `assert_not_sent_to`, `assert_sent_on_demand`, `assert_count` and `assert_nothing_sent`.
- [ ] **S6-05** `make:notification` stub, notifications docs page, tag `v0.3.0`.

**Done when:** the same notification lands in mail and database through the queue, and read/unread state is scoped per notifiable.

### Sprint 7: Scheduling (Celery Beat)
Goal: Laravel's fluent scheduler, compiled to Celery Beat. Release **0.4.0**.

- [ ] **S7-01** Add `croniter`. Build the `Schedule` registry, which loads the module named in `FICTION["schedule"]["module"]`.
- [ ] **S7-02** Task types:
  - `schedule.job(Job(...))`
  - `schedule.command("name", *args)`, which runs `call_command` in a task
  - `schedule.call("dotted.path.to.callable")`. Beat needs an importable target, so lambdas are rejected with a clear error.
- [ ] **S7-03** Fluent frequencies: `every_minute` through `yearly`, `daily_at`, `twice_daily`, `weekdays`, `weekends`, day-of-week helpers, `cron()` (validated with croniter), `timezone()` and `between()`.
- [ ] **S7-04** Compiler that turns the schedule into Celery `beat_schedule` entries (`crontab`). It's exposed as `fiction_kit.scheduling.beat_schedule()` for the project's Celery app.
- [ ] **S7-05** Run-time constraints, evaluated in a wrapper task when Beat fires: `when()`, `skip()`, `environments()`, `without_overlapping(expires)` (cache lock), and `on_one_server()` (per-run cache lock, a safety net if two Beat processes run).
- [ ] **S7-06** Hooks: `before()`, `after()`, `on_success()`, `on_failure()`. Hooks are dotted paths for the same Beat reason.
- [ ] **S7-07** `schedule:list` (next run via croniter) and `schedule:work` (wraps `celery beat`). Tests use frozen time and cover DST and timezones. *(needs `time-machine` approval)*
- [ ] **S7-08** Scheduling docs (including "run exactly one Beat process"), tag `v0.4.0`.

**Done when:** the compiled Beat schedule matches the expected crontabs, and overlap and one-server locks hold under concurrent runs.

### Sprint 8: Broadcasting, core
Goal: send events to a Pusher-protocol server.

- [ ] **S8-01** Add the `[pusher]` extra. Broadcast manager with `pusher`, `log` and `null` drivers. Host, port and scheme are configurable for Soketi and Reverb.
- [ ] **S8-02** `ShouldBroadcast` (queued) and `ShouldBroadcastNow` events with `broadcast_on()`, `broadcast_as()`, `broadcast_with()`, `broadcast_queue` and `broadcast_when()`.
- [ ] **S8-03** Channel types: `Channel`, `PrivateChannel` (`private-`) and `PresenceChannel` (`presence-`).
- [ ] **S8-04** `broadcast(event).to_others()`: middleware reads the `X-Socket-ID` header and the driver excludes that socket.
- [ ] **S8-05** Payload size check against the driver's limit (Pusher: 10 KB), with a clear error instead of a silent drop.
- [ ] **S8-06** `Broadcast.fake()` with `assert_broadcast`, `assert_broadcast_on` and `assert_nothing_broadcast`.

**Done when:** events reach a mocked Pusher HTTP API with the correct channels, names and payloads.

### Sprint 9: Broadcasting, authorization and example app
Goal: private and presence channels working with `laravel-echo`. Release **0.5.0**.

- [ ] **S9-01** Channel authorization registry: `channels.channel("orders.{order_id}", callback)`. Callbacks return `bool`, or a user dict for presence channels. Unknown channels are denied.
- [ ] **S9-02** `/broadcasting/auth` view: requires login and CSRF, returns the HMAC-SHA256 auth signature and presence `channel_data`, answers 403 on deny, and leaks no internal details.
- [ ] **S9-03** Notification `broadcast` channel (`to_broadcast()`) on each notifiable's private channel, with a configurable channel name.
- [ ] **S9-04** `example_project/`: a Django site plus a small Bun/Vite page using `laravel-echo`, covering one public, one private and one presence channel. *(needs Soketi/Reverb approval)*
- [ ] **S9-05** Tests for both allowed and denied subscriptions: an anonymous user, a different user, and an unknown channel are all rejected.
- [ ] **S9-06** Broadcasting docs page, tag `v0.5.0`.

**Done when:** the example works end to end against a local Soketi or Reverb server, and all denial cases are covered by tests.

### Sprint 10: Hardening and 1.0
Goal: production readiness.

- [ ] **S10-01** Complete docs: one page per feature mirroring the Laravel docs, a "Coming from Laravel" mapping page, and a known-differences list (Celery vs Laravel workers, Beat vs `schedule:run`).
- [ ] **S10-02** Security review of the whole package (`/security-review` and the secure-coding checklist), with every finding fixed or documented.
- [ ] **S10-03** Load test: throughput and memory of `queue:work` on both brokers, with results recorded in the docs.
- [ ] **S10-04** Release automation: GitHub Actions builds and publishes to TestPyPI, then PyPI, using trusted publishing (no API tokens stored).
- [ ] **S10-05** Final API review for naming consistency, deprecation policy and versioning policy. Tag `v1.0.0`.

## 5. Security requirements (cross-cutting)

| Area | Rule | Sprint |
|---|---|---|
| Job payloads | JSON only, never pickle. Celery `accept_content=["json"]`. Payloads are signed and verified before running | 0–1 |
| Logs | Failed-job records and logs keep exception class and message, but not full payloads that may hold personal data | 2 |
| Mail | Escape user data before markdown rendering. Preview view only when `DEBUG` and staff | 4 |
| Notifications | Every query is scoped to its notifiable (no IDOR) | 6 |
| Scheduling | Only importable dotted paths, no `eval`. Commands run via `call_command`, never a shell | 7 |
| Broadcasting | Deny by default. Auth endpoint needs login and CSRF. Secrets only from settings/env. Payload size checked | 8–9 |
| Supply chain | Lockfile committed, `pip-audit` in CI, SHA-pinned GitHub Actions, trusted publishing | all |

## 6. Known differences from Laravel (to document, not to hide)

- **Workers:** Celery runs them, not our own loop. `--max-jobs` maps to `--max-tasks-per-child`. Per-job `timeout` uses Celery time limits, which need the prefork pool on Unix.
- **Scheduler:** it runs under Celery Beat, so only one Beat process may run. `on_one_server` is a safety net, not the main guarantee. Scheduled closures must be importable dotted paths.
- **Broadcasting:** the client side uses `laravel-echo` with its Pusher connector. Django Channels isn't supported in 1.0.
- **Naming:** facades become module-level objects (`Mail`, `Queue`, `Bus`, `Notification`, `Broadcast`), and method names are snake_case.

## 7. Open items

- Approvals listed in "Dependencies still awaiting approval".
- GitHub repository: `jdgaitancp/django-fiction-kit` (remote `origin`). CI runs on pushes to `main` and on pull requests.
- PyPI account and trusted-publisher setup (Sprint 10).

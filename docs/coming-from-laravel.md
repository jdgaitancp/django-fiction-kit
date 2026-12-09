# Coming from Laravel

Fiction Kit keeps Laravel's concepts, class shapes and workflow, written as idiomatic
Python. Use this page to find the Fiction Kit name for something you already know.

## Naming rules

- Facades become module-level objects: `Mail`, `Queue`, `Bus`, `Notification`, `Broadcast`.
- Methods are snake_case: `onQueue()` becomes `on_queue()`, and `toMail()` becomes `to_mail()`.
- `php artisan queue:work` becomes `python manage.py fiction queue:work`. See
  [Console commands](console.md).
- `config/queue.php`, `config/mail.php` and the others become sections of one `FICTION` setting.
  See [Configuration](configuration.md).

## Concept map

| Laravel | Fiction Kit | Status |
|---|---|---|
| `php artisan list` | `manage.py fiction list` | Available |
| Custom Artisan commands | `FictionCommand` + `@register` in `fiction_commands.py` | Available |
| `config/*.php` | `FICTION = {...}`, read with `fiction_kit.conf.get_config()` | Available |
| `SerializesModels` | Models stored by reference and re-fetched (see [Payloads](payloads.md)) | Available |
| Serialized job payloads | Signed JSON payloads (`fiction_kit.signing`) | Available |
| `ShouldBeEncrypted` | No equivalent yet: payloads are signed (tamper-proof) but **not encrypted** | Not planned for 1.0 |
| `ProcessPodcast::dispatch($podcast)->onQueue('audio')` | `ProcessPodcast(podcast).on_queue("audio").dispatch()` | Available |
| `dispatchSync()`, `dispatchIf()`, `->delay()`, `->onConnection()` | `dispatch_sync()`, `dispatch_if()`, `.delay()`, `.on_connection()` | Available |
| `$tries`, `$backoff`, `$timeout`, `$maxExceptions`, `retryUntil()` | `tries`, `backoff`, `timeout`, `max_exceptions`, `retry_until()` | Available |
| `->afterCommit()`, `->beforeCommit()`, `$afterCommit` | `.after_commit()`, `.before_commit()`, `after_commit = False`. On by default | Available |
| `config/queue.php` connections | `FICTION["queue"]["connections"]` (`redis`, `rabbitmq`, `sync`) | Available |
| `php artisan queue:work` | `fiction queue:work` | Available |
| `php artisan make:job ProcessPodcast` | `fiction make:job ProcessPodcast --app=podcasts` | Available |
| `failed_jobs` table, `queue.failed.driver` | `fiction_failed_jobs` table, `FICTION["queue"]["failed"]["driver"]` (`database`, `null`) | Available |
| `queue:failed`, `queue:retry`, `queue:forget`, `queue:flush`, `queue:prune-failed` | Same names under `fiction`. `queue:retry` takes IDs, `all` and `--queue` (no `--range`: IDs are UUIDs). `queue:flush` asks first; `--force` skips it | Available |
| `public function middleware()`, `$this->release(10)` | `def middleware(self)`, `self.release(10)` | Available |
| `WithoutOverlapping`, `RateLimited`, `RateLimiter::for()` | `fiction_kit.queue.middleware.WithoutOverlapping`, `RateLimited`, `fiction_kit.rate_limiting.rate_limiter.define()` | Available |
| `implements ShouldBeUnique`, `ShouldBeUniqueUntilProcessing`, `uniqueId()`, `$uniqueFor` | `class SyncReport(ShouldBeUnique, Job)`, `ShouldBeUniqueUntilProcessing`, `unique_id()`, `unique_for` | Available |
| `Bus::chain([...])`, `Queue::fake()` | `Bus.chain([...])`, `Queue.fake()` | Planned, 0.1.0 |
| `Mail::to($user)->queue(new OrderShipped($order))` | `Mail.to(user).queue(OrderShipped(order))` | Planned, 0.2.0 |
| Markdown mailables | Markdown mail templates | Planned, 0.2.0 |
| `$user->notify(new InvoicePaid($invoice))` | `user.notify(InvoicePaid(invoice))` | Planned, 0.3.0 |
| `Notifiable` trait | `Notifiable` model mixin | Planned, 0.3.0 |
| `Schedule::command('reports:daily')->dailyAt('06:00')` | `schedule.command("reports:daily").daily_at("06:00")` | Planned, 0.4.0 |
| `broadcast(new OrderShipmentStatusUpdated($order))->toOthers()` | `broadcast(OrderShipmentStatusUpdated(order)).to_others()` | Planned, 0.5.0 |
| `Broadcast::channel('orders.{orderId}', ...)` | `channels.channel("orders.{order_id}", ...)` | Planned, 0.5.0 |

Planned APIs follow the [build plan](PLAN.md) and may change before they ship.

## Known differences

These are deliberate. They're documented here rather than hidden.

- **Workers:** Celery runs the workers, not a loop of Fiction Kit's own. `--max-jobs` maps to
  Celery's `--max-tasks-per-child`. A per-job `timeout` uses Celery time limits, which need the
  prefork pool on Unix.
- **Scheduler:** schedules run under Celery Beat instead of a cron entry calling
  `schedule:run`. Only one Beat process may run. `on_one_server()` is a safety net, not the main
  guarantee. Scheduled callables must be importable dotted paths, not closures.
- **Broadcasting:** the client side uses `laravel-echo` with its Pusher connector, against
  Pusher, Soketi, Laravel Reverb or Ably. Django Channels isn't supported in 1.0.
- **Dispatching:** `dispatch()` is the last call in the chain, after the options:
  `Job(...).on_queue("audio").dispatch()`. Laravel sends the job when its `PendingDispatch` is
  destroyed, so options can follow `dispatch()`. Python has no reliable equivalent.
- **`retry_after`:** defaults to 3600 seconds (Celery's `visibility_timeout`), not Laravel's 90.
  Celery only acknowledges a job once it finishes, so Redis would deliver any job still running
  or delayed past `retry_after` a second time.
- **Timeouts:** a job's `timeout` raises `SoftTimeLimitExceeded` inside `handle()`, so
  `failed()` still runs; the process is killed only 5 seconds later. Laravel kills the worker
  at the timeout.
- **Redelivered jobs:** a job redelivered after a worker crash keeps its attempt count.
  Laravel counts each delivery as an attempt.
- **Job middleware:** `WithoutOverlapping` locks expire with the attempt's time limit by
  default, where Laravel's never expire. Rate limit windows are aligned to the clock. An
  unknown rate limiter name fails the job instead of running it unlimited. `release()` on a
  synchronous job raises `JobReleased`.
- **Unique jobs:** the lock is taken when the job is sent (at commit for `after_commit`
  jobs), so a rollback never leaves it held; inside a transaction `dispatch()` can't know
  yet and returns `True`. `dispatch()` returns whether the job was sent, where Laravel's
  silently does nothing for a duplicate.
- **Payloads:** they're signed JSON, never PHP-style serialized objects. Only the types listed
  in [Payloads and security](payloads.md) can be passed to a job.
- **Command options:** Django's global options (`--settings`, `--verbosity`) go before the
  subcommand: `manage.py fiction --verbosity 2 queue:work`.

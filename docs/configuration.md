# Configuration

Fiction Kit reads one Django setting, `FICTION`: a dict with a section per feature.
It's optional. Without it, every section uses its defaults.

```python
# settings.py
FICTION = {
    "queue": {...},
    "mail": {...},
    "broadcast": {...},
    "schedule": {...},
}
```

| Key | Used by | Status |
|---|---|---|
| `queue` | [Queues](queues.md) | Available (connections) |
| `mail` | [Mail](mail.md) | Planned for 0.2.0 |
| `schedule` | [Task scheduling](scheduling.md) | Planned for 0.4.0 |
| `broadcast` | [Broadcasting](broadcasting.md) | Planned for 0.5.0 |

Each section's own keys and defaults are documented on its feature page once that feature
ships. Until then, the contents of a section aren't validated.

## `queue`

Like Laravel's `config/queue.php`: a default connection and the named connections jobs can
use.

```python
FICTION = {
    "queue": {
        "default": "redis",
        "connections": {
            "redis": {
                "driver": "redis",
                "url": env("REDIS_URL"),  # redis:// or rediss://
                "queue": "default",  # optional, default "default"
                "retry_after": 3600,  # optional, seconds; see below
            },
            "rabbitmq": {
                "driver": "rabbitmq",
                "url": env("RABBITMQ_URL"),  # amqp:// or amqps://
                "queue": "default",
            },
            "sync": {"driver": "sync"},
        },
        "celery_app": "proj.celery:app",  # needed by queue:work
        "failed": {"driver": "database"},  # optional; "null" records nothing
    },
}
```

| Driver | Keys | What it does |
|---|---|---|
| `redis` | `url` (required), `queue`, `retry_after` | Sends jobs to Redis through Celery. Needs `django-fiction-kit[redis]`. |
| `rabbitmq` | `url` (required), `queue` | Sends jobs to RabbitMQ through Celery. |
| `sync` | none | Runs jobs immediately in the dispatching process. Useful in development and tests. |

- Without a `queue` section, there is one connection, `sync`, and it's the default.
- `default` must name one of the connections.
- `retry_after` is how long Redis waits before handing an unacknowledged job to another worker
  (Celery's `visibility_timeout`). Set it above your longest job `timeout` **and** your
  longest `delay()`, or those jobs run twice. It defaults to 3600 seconds.
- `celery_app` is the `module:attribute` path of your Celery app. Only its shape is checked
  at startup; `queue:work` imports it.
- `failed` chooses where jobs that fail for good are recorded: `database` (the default, the
  `fiction_failed_jobs` table) or `null` (not recorded). See
  [Failed jobs](queues.md#failed-jobs).
- Keep broker URLs, which contain passwords, in environment variables.

## Validation

`FICTION` is validated when Django starts (in the app's `ready()`), so a mistake fails fast
instead of on the first job. Each of these raises `django.core.exceptions.ImproperlyConfigured`:

- `FICTION` isn't a dict.
- A section isn't a dict, e.g. `FICTION = {"queue": "redis"}`.
- An unknown key, with a hint when it's close to a valid one:

  ```text
  Unknown key 'queues' in FICTION. Did you mean 'queue'? Valid keys: broadcast, mail, queue, schedule.
  ```

Error messages name keys and types but never values, because sections will hold
passwords and API keys.

## Reading the config in code

```python
from fiction_kit.conf import get_config

config = get_config()
config.queue  # read-only mapping
```

`get_config()` returns a cached, immutable `FictionConfig`. It holds a copy of your
settings, so later changes to the `FICTION` dict don't affect it. The cache is cleared
whenever the setting changes through Django's `setting_changed` signal, so
`override_settings(FICTION=...)` works in tests.

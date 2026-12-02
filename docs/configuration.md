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
| `queue` | [Queues](queues.md) | In progress for 0.1.0 |
| `mail` | [Mail](mail.md) | Planned for 0.2.0 |
| `schedule` | [Task scheduling](scheduling.md) | Planned for 0.4.0 |
| `broadcast` | [Broadcasting](broadcasting.md) | Planned for 0.5.0 |

Each section's own keys and defaults are documented on its feature page once that feature
ships. Until then, the contents of a section aren't validated.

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

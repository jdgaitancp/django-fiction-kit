# django-fiction-kit documentation

Laravel-style queues, mail, notifications, scheduling and broadcasting for Django.

> **Status: pre-alpha.** Only the foundations exist so far. Pages for features that
> aren't built yet are marked *planned*, and their APIs may change.
> See the [build plan](PLAN.md) for what each release will contain.

## Getting started

1. Install the package (not on PyPI yet), then add the app:

   ```python
   INSTALLED_APPS = [
       # ...
       "fiction_kit",
   ]
   ```

2. Optionally configure it with a `FICTION` setting. See [Configuration](configuration.md).
3. Run `python manage.py fiction` to see the available commands.

Requirements: Python 3.12+, Django 5.2 LTS, 6.0 or 6.1, PostgreSQL, and Celery 5.7+
(installed with the package; add the `redis` extra for a Redis broker).

## Guides

| Page | Status |
|---|---|
| [Configuration](configuration.md) | Available |
| [Console commands](console.md) | Available |
| [Payloads and security](payloads.md) | Available |
| [Coming from Laravel](coming-from-laravel.md) | Available |
| [Queues](queues.md) | In progress for 0.1.0 |
| [Mail](mail.md) | Planned for 0.2.0 |
| [Notifications](notifications.md) | Planned for 0.3.0 |
| [Task scheduling](scheduling.md) | Planned for 0.4.0 |
| [Broadcasting](broadcasting.md) | Planned for 0.5.0 |

## Architecture decisions

- [ADR 0001: Celery integration](adr/0001-celery-integration.md)

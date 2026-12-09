# django-fiction-kit

Laravel-style **queues, mail, notifications, scheduling and broadcasting** for Django.

> Status: pre-alpha. Only the foundations exist (configuration, signed JSON payloads and the
> `fiction` command). See the [documentation](docs/index.md), and [`docs/PLAN.md`](docs/PLAN.md)
> for the sprint plan and what each release will contain.

## Goals

If you know Laravel, you should feel at home:

```python
# Planned API (not implemented yet)
user.notify(InvoicePaid(invoice))
Mail.to(user).queue(OrderShipped(order))
ProcessPodcast(podcast).on_queue("audio").dispatch()
schedule.command("reports:daily").daily_at("06:00").without_overlapping()
broadcast(OrderShipmentStatusUpdated(order)).to_others()
```

Under the hood: Celery (Redis or RabbitMQ) for queues, Celery Beat for scheduling, Django's
email backends for mail, and the Pusher protocol (Soketi, Laravel Reverb, Pusher, Ably) for
broadcasting, so the frontend can use `laravel-echo` unchanged.

## Requirements

- Python 3.12+
- Django 5.2 LTS, 6.0 or 6.1
- PostgreSQL
- Celery 5.7+ (installed with the package). For a Redis broker, install the
  `redis` extra: `django-fiction-kit[redis]`

## Development

```bash
uv sync                                   # install the package and dev tools
uv run pre-commit install                 # run ruff, mypy and file checks on each commit
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                             # coverage must stay >= 90%
uv run pip-audit
```

The Redis integration tests start a real Celery worker. They run when `REDIS_URL` is set
(CI does) and are skipped otherwise:

```bash
REDIS_URL=redis://localhost:6379/15 uv run pytest
```

Tests need a running PostgreSQL (15 or newer). They connect to `DATABASE_URL`, which defaults to
`postgres://localhost:5432/fiction_kit` as your OS user. The test runner creates and drops
its own `test_fiction_kit` database, so the role needs `CREATEDB`. Point the tests elsewhere with:

```bash
DATABASE_URL=postgres://user:password@host:5432/fiction_kit uv run pytest
```

Work is test-first: write a failing pytest test, then the code. Commits follow
[Conventional Commits](https://www.conventionalcommits.org/).

## License

MIT. See [LICENSE](LICENSE).

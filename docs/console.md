# Console commands

Laravel has `php artisan queue:work`. Django command names can't contain colons, so
Fiction Kit has one management command, `fiction`, with subcommands:

```bash
python manage.py fiction                      # same as `fiction list`
python manage.py fiction list                 # all commands, grouped by namespace
python manage.py fiction <command> --help     # help for one command
```

Django's own options, such as `--settings`, `--verbosity` or `--no-color`, go **before**
the subcommand name. Everything after the name belongs to the subcommand:

```bash
python manage.py fiction --settings=config.settings.prod list
```

An unknown command exits with status 1 and suggests the closest match. A subcommand's
argument error prints its usage and exits with status 2.

## Built-in commands

| Command | Description |
|---|---|
| `list` | List all fiction commands. |
| `queue:work` | Start a Celery worker that processes queued jobs. See [Queues](queues.md#running-the-worker). |
| `queue:failed` | List failed jobs. See [Queues](queues.md#managing-failed-jobs). |
| `queue:retry <id…\|all>` | Retry failed jobs, by ID, all of them, or `--queue`. |
| `queue:forget <id>` | Delete one failed job. |
| `queue:flush` | Delete all failed jobs, after confirmation (`--force` skips it). |
| `queue:prune-failed` | Delete failed jobs older than `--hours` (default 24). |
| `make:job` | Create a job class in an app. See [Queues](queues.md#generating-a-job). |

The other queue commands, the schedule commands and the other `make:*` commands arrive with
their features.

## Writing your own command

Create a `fiction_commands.py` module in any installed app. Subclass `FictionCommand` and
decorate it with `@register`. Fiction Kit imports that module from every installed app
when `fiction` runs, so there's nothing else to wire up.

```python
# myapp/fiction_commands.py
from django.core.management.base import CommandError, CommandParser

from fiction_kit.console import FictionCommand, register


@register
class ReportsDailyCommand(FictionCommand):
    name = "reports:daily"
    help = "Send the daily sales report."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, **options: object) -> None:
        if options["dry_run"]:
            self.stdout.write("Dry run: nothing sent.")
            return
        ...
        self.stdout.write(self.style.SUCCESS("Report sent."))
```

```bash
python manage.py fiction reports:daily --dry-run
```

The class mirrors Django's `BaseCommand`:

- `name`: either `command` or `namespace:command`. Use lowercase letters, digits and
  hyphens, e.g. `queue:prune-failed`.
- `help`: shown in `fiction list` and in `--help`.
- `add_arguments(parser)`: optional. It gets an `argparse` parser.
- `handle(**options)`: required. Raise `CommandError` to fail with a message.
- `self.stdout`, `self.stderr` and `self.style`: the same helpers as in `BaseCommand`.

Names are unique. Registering a name that's already taken, including a built-in one,
raises `ImproperlyConfigured` naming both classes.

## Testing a command

```python
from io import StringIO

from django.core.management import call_command


def test_dry_run_sends_nothing() -> None:
    out = StringIO()
    call_command("fiction", "reports:daily", "--dry-run", stdout=out)
    assert "nothing sent" in out.getvalue()
```

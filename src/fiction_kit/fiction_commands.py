"""Built-in ``fiction`` subcommands, discovered like any project's ``fiction_commands``."""

import argparse
import datetime
from collections.abc import Callable
from itertools import groupby

from django.core.management.base import CommandError, CommandParser
from django.utils import timezone

from fiction_kit import console
from fiction_kit.console import NAMESPACE_SEPARATOR, FictionCommand, register
from fiction_kit.queue import failed_jobs
from fiction_kit.queue.models import FailedJob
from fiction_kit.queue.worker import (
    DEFAULT_TIMEOUT,
    DEFAULT_WORKER_TRIES,
    WorkerError,
    WorkerOptions,
    prepare_worker,
)
from fiction_kit.support.stubs import StubError, make_class

# Space between the name column and the help column.
COLUMN_GAP = 2
# Laravel's `queue:prune-failed` default.
DEFAULT_PRUNE_HOURS = 24
FAILED_AT_FORMAT = "%Y-%m-%d %H:%M:%S"
INVALID_PAYLOAD = "(invalid payload)"
CONFIRMATIONS = ("y", "yes")


def _namespace(command: type[FictionCommand]) -> str:
    namespace, separator, _ = command.name.partition(NAMESPACE_SEPARATOR)
    return namespace if separator else ""


@register
class ListCommand(FictionCommand):
    name = "list"
    help = "List all fiction commands."

    def handle(self, **options: object) -> None:
        # Like `php artisan list`: commands without a namespace first, then one group each.
        commands = sorted(console.registry.commands(), key=lambda c: (_namespace(c), c.name))
        width = max(len(command.name) for command in commands) + COLUMN_GAP
        self.stdout.write(self.style.MIGRATE_HEADING("Usage:"))
        self.stdout.write("  manage.py fiction <command> [arguments]")
        self.stdout.write("  Django options such as --settings or --verbosity go before <command>.")
        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Available commands:"))
        for namespace, group in groupby(commands, key=_namespace):
            if namespace:
                self.stdout.write(self.style.MIGRATE_HEADING(f" {namespace}"))
            for command in group:
                name = self.style.SUCCESS(command.name.ljust(width))
                self.stdout.write(f"  {name}{command.help}")


def _int_at_least(minimum: int) -> Callable[[str], int]:
    def parse(value: str) -> int:
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
        if number < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}")
        return number

    return parse


def _queue_names(value: str) -> tuple[str, ...]:
    names = tuple(name.strip() for name in value.split(","))
    if not all(names):
        raise argparse.ArgumentTypeError("expected comma-separated queue names, e.g. high,default")
    return names


@register
class QueueWorkCommand(FictionCommand):
    name = "queue:work"
    help = "Start a Celery worker that processes queued jobs."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "connection", nargs="?", help="Connection name; the default connection if omitted."
        )
        parser.add_argument(
            "--queue", type=_queue_names, default=(), help="Queues to process, e.g. high,default."
        )
        parser.add_argument(
            "--concurrency", type=_int_at_least(1), help="Worker processes (default: CPUs)."
        )
        parser.add_argument(
            "--timeout",
            type=_int_at_least(0),
            default=DEFAULT_TIMEOUT,
            help="Seconds a job may run, unless it sets its own; 0 for no limit.",
        )
        parser.add_argument(
            "--tries",
            type=_int_at_least(0),
            default=DEFAULT_WORKER_TRIES,
            help="Attempts for jobs that don't set tries; 0 retries forever.",
        )
        parser.add_argument(
            "--max-jobs",
            type=_int_at_least(1),
            help="Jobs a worker process runs before it's replaced.",
        )

    def handle(self, **options: object) -> None:
        worker_options = WorkerOptions(
            connection=_optional(options["connection"], str),
            queues=_typed(options["queue"], tuple),
            concurrency=_optional(options["concurrency"], int),
            timeout=_typed(options["timeout"], int),
            tries=_typed(options["tries"], int),
            max_jobs=_optional(options["max_jobs"], int),
        )
        try:
            worker = prepare_worker(worker_options)
        except WorkerError as error:
            raise CommandError(str(error)) from None
        self.stdout.write(
            f"Processing jobs from the {worker.connection.name!r} connection on queues: "
            f"{', '.join(worker.queues)}"
        )
        worker.app.worker_main(argv=worker.argv)


@register
class QueueFailedCommand(FictionCommand):
    name = "queue:failed"
    help = "List all failed queue jobs."

    def handle(self, **options: object) -> None:
        summaries = failed_jobs.summaries()
        if not summaries:
            self.stdout.write("No failed jobs.")
            return
        rows = [
            (
                timezone.localtime(summary.failed_at).strftime(FAILED_AT_FORMAT),
                str(summary.id),
                f"{summary.connection}@{summary.queue}",
                summary.job_class or INVALID_PAYLOAD,
            )
            for summary in summaries
        ]
        header = ("Failed at", "ID", "Connection@Queue", "Job")
        widths = [max(len(cells[i]) for cells in [header, *rows]) for i in range(len(header))]
        self.stdout.write(self.style.MIGRATE_HEADING(_table_row(header, widths)))
        for cells in rows:
            self.stdout.write(_table_row(cells, widths))


def _table_row(cells: tuple[str, ...], widths: list[int]) -> str:
    gap = " " * COLUMN_GAP
    return gap.join(cell.ljust(width) for cell, width in zip(cells, widths, strict=True)).rstrip()


@register
class QueueRetryCommand(FictionCommand):
    name = "queue:retry"
    help = "Retry failed queue jobs."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "id", nargs="*", help=f"IDs of the failed jobs to retry, or '{failed_jobs.ALL}'."
        )
        parser.add_argument("--queue", help="Retry every failed job of this queue.")

    def handle(self, **options: object) -> None:
        job_ids = _typed(options["id"], list)
        queue = _optional(options["queue"], str)
        if not job_ids and queue is None:
            raise CommandError(f"Give failed job IDs, '{failed_jobs.ALL}', or --queue.")
        selection = failed_jobs.select([str(job_id) for job_id in job_ids], queue=queue)
        for job_id in selection.missing:
            self.stderr.write(f"No failed job with ID {job_id}.")
        if not selection.rows and not selection.missing:
            self.stdout.write("No failed jobs to retry.")
            return
        problems = len(selection.missing)
        for row in selection.rows:
            reason = _retry(row)
            if reason is None:
                self.stdout.write(self.style.SUCCESS(f"Retried failed job {row.pk}."))
            else:
                problems += 1
                self.stderr.write(f"Couldn't retry failed job {row.pk}: {reason}.")
        if problems:
            raise CommandError(f"{_failed_jobs(problems)} couldn't be retried.")


def _retry(row: FailedJob) -> str | None:
    """Retry ``row``; return why it couldn't be, or ``None``."""
    try:
        failed_jobs.retry(row)
    except failed_jobs.RetryRefused as refused:
        return str(refused)
    except Exception as error:
        # A broker error, or a sync job failing again: the class only, since an error's
        # message may hold job data. A failing sync job's details are in its failed() hook.
        return type(error).__name__
    return None


@register
class QueueForgetCommand(FictionCommand):
    name = "queue:forget"
    help = "Delete a failed queue job."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("id", help="ID of the failed job to delete.")

    def handle(self, **options: object) -> None:
        job_id = _typed(options["id"], str)
        if not failed_jobs.forget(job_id):
            raise CommandError(f"No failed job with ID {job_id}.")
        self.stdout.write(self.style.SUCCESS(f"Deleted failed job {job_id}."))


@register
class QueueFlushCommand(FictionCommand):
    name = "queue:flush"
    help = "Delete all failed queue jobs."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--force", action="store_true", help="Don't ask for confirmation.")

    def handle(self, **options: object) -> None:
        total = failed_jobs.count()
        if not total:
            self.stdout.write("No failed jobs to flush.")
            return
        if not _typed(options["force"], bool) and not _confirm(
            f"Delete all {_failed_jobs(total)}? This can't be undone. [y/N] "
        ):
            self.stdout.write("Flush cancelled.")
            return
        deleted = failed_jobs.flush()
        self.stdout.write(self.style.SUCCESS(f"Deleted {_failed_jobs(deleted)}."))


def _confirm(prompt: str) -> bool:
    try:
        answer = input(prompt)
    except EOFError:
        # No terminal (e.g. cron or CI): never delete without an explicit yes.
        return False
    return answer.strip().lower() in CONFIRMATIONS


@register
class QueuePruneFailedCommand(FictionCommand):
    name = "queue:prune-failed"
    help = "Delete failed queue jobs older than a number of hours."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--hours",
            type=_int_at_least(0),
            default=DEFAULT_PRUNE_HOURS,
            help="Delete jobs that failed more than this many hours ago (default %(default)s).",
        )

    def handle(self, **options: object) -> None:
        hours = _typed(options["hours"], int)
        deleted = failed_jobs.prune(datetime.timedelta(hours=hours))
        unit = "hour" if hours == 1 else "hours"
        self.stdout.write(
            self.style.SUCCESS(f"Deleted {_failed_jobs(deleted)} older than {hours} {unit}.")
        )


def _failed_jobs(count: int) -> str:
    return f"{count} failed job" if count == 1 else f"{count} failed jobs"


@register
class MakeJobCommand(FictionCommand):
    name = "make:job"
    help = "Create a new job class in an app's jobs package."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("name", help="Class name in PascalCase, e.g. ProcessPodcast.")
        parser.add_argument("--app", required=True, help="Label of the app to put the job in.")
        parser.add_argument("--force", action="store_true", help="Overwrite an existing file.")

    def handle(self, **options: object) -> None:
        try:
            path = make_class(
                stub="job.py-tpl",
                class_name=_typed(options["name"], str),
                app_label=_typed(options["app"], str),
                package="jobs",
                force=_typed(options["force"], bool),
            )
        except StubError as error:
            raise CommandError(str(error)) from None
        self.stdout.write(self.style.SUCCESS(f"Job created: {path}"))


def _typed[T](value: object, expected: type[T]) -> T:
    # argparse already converted the value; this narrows it for the type checker.
    if not isinstance(value, expected):
        raise TypeError(f"Expected {expected.__name__}, got {type(value).__name__}.")
    return value


def _optional[T](value: object, expected: type[T]) -> T | None:
    return None if value is None else _typed(value, expected)

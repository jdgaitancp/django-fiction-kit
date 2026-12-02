"""Built-in ``fiction`` subcommands, discovered like any project's ``fiction_commands``."""

import argparse
from collections.abc import Callable
from itertools import groupby

from django.core.management.base import CommandError, CommandParser

from fiction_kit import console
from fiction_kit.console import NAMESPACE_SEPARATOR, FictionCommand, register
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

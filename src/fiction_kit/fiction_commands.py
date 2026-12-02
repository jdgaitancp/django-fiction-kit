"""Built-in ``fiction`` subcommands, discovered like any project's ``fiction_commands``."""

from itertools import groupby

from fiction_kit import console
from fiction_kit.console import NAMESPACE_SEPARATOR, FictionCommand, register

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

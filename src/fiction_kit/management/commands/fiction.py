import argparse
import difflib
import os
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from fiction_kit import console

DEFAULT_COMMAND = "list"


class Command(BaseCommand):
    help = "Run a Fiction Kit command, e.g. `fiction queue:work`. See `fiction list`."

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # Any: mirrors BaseCommand.
        super().__init__(*args, **kwargs)
        self._prog = "manage.py fiction"
        self._from_command_line = False

    def run_from_argv(self, argv: list[str]) -> None:
        # Real CLI use: let subcommand parse errors print usage and exit, like Django does.
        self._from_command_line = True
        super().run_from_argv(argv)

    def create_parser(self, prog_name: str, subcommand: str, **kwargs: Any) -> CommandParser:
        self._prog = f"{os.path.basename(prog_name)} {subcommand}".strip()
        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("command_name", nargs="?", default=DEFAULT_COMMAND, metavar="command")
        # Everything after the subcommand name, including --help, belongs to the subcommand.
        parser.add_argument("command_args", nargs=argparse.REMAINDER, metavar="arguments")

    def handle(self, *args: str, **options: Any) -> None:
        console.autodiscover()
        name: str = options["command_name"]
        command_class = console.registry.get(name)
        if command_class is None:
            raise CommandError(self._unknown_command_message(name))
        parser = CommandParser(
            prog=f"{self._prog} {name}",
            description=command_class.help or None,
            called_from_command_line=self._from_command_line,
        )
        command = command_class(stdout=self.stdout, stderr=self.stderr, style=self.style)
        command.add_arguments(parser)
        parsed = parser.parse_args(options["command_args"])
        command.handle(**vars(parsed))

    def _unknown_command_message(self, name: str) -> str:
        known = [command.name for command in console.registry.commands()]
        message = f"Unknown command {name!r}."
        suggestions = difflib.get_close_matches(name, known, n=1)
        if suggestions:
            message += f" Did you mean {suggestions[0]!r}?"
        return f"{message} Run `{self._prog} list` to see all commands."

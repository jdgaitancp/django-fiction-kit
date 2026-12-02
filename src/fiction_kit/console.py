"""Subcommands of ``manage.py fiction``, Fiction Kit's take on ``php artisan``.

Django command names can't contain colons, so ``queue:work`` and friends are
subcommands of a single ``fiction`` command. Define one by subclassing
``FictionCommand`` and decorating it with ``@register`` in a ``fiction_commands``
module of any installed app; the ``fiction`` command discovers those modules itself.
"""

import re
from abc import ABC, abstractmethod
from typing import ClassVar

from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import CommandParser, OutputWrapper
from django.core.management.color import Style
from django.utils.module_loading import autodiscover_modules

COMMANDS_MODULE = "fiction_commands"
NAMESPACE_SEPARATOR = ":"
# "list", "queue:work", "queue:prune-failed": an optional namespace, lowercase segments.
NAME_PATTERN = re.compile(r"[a-z][a-z0-9-]*(:[a-z][a-z0-9-]*)?")


class FictionCommand(ABC):
    """Base class for ``fiction`` subcommands, shaped like Django's ``BaseCommand``."""

    name: ClassVar[str]
    help: ClassVar[str] = ""

    def __init__(self, *, stdout: OutputWrapper, stderr: OutputWrapper, style: Style) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.style = style

    def add_arguments(self, parser: CommandParser) -> None:  # noqa: B027  # optional hook, like BaseCommand
        """Add the subcommand's arguments; none by default."""

    @abstractmethod
    def handle(self, **options: object) -> None:
        """Run the subcommand. Raise ``CommandError`` to fail with a message."""


class CommandRegistry:
    def __init__(self) -> None:
        self._commands: dict[str, type[FictionCommand]] = {}

    def register[C: type[FictionCommand]](self, command: C) -> C:
        if not (isinstance(command, type) and issubclass(command, FictionCommand)):
            raise TypeError("Only FictionCommand subclasses can be registered.")
        name = getattr(command, "name", None)
        if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
            raise ImproperlyConfigured(
                f"{_path(command)} needs a name like 'list' or 'queue:work': lowercase "
                "letters, digits and hyphens, with at most one ':' namespace."
            )
        existing = self._commands.get(name)
        if existing is not None:
            raise ImproperlyConfigured(
                f"Command {name!r} is already registered by {_path(existing)}; "
                f"{_path(command)} can't reuse the name."
            )
        self._commands[name] = command
        return command

    def get(self, name: str) -> type[FictionCommand] | None:
        return self._commands.get(name)

    def commands(self) -> list[type[FictionCommand]]:
        return [self._commands[name] for name in sorted(self._commands)]


registry = CommandRegistry()


def register[C: type[FictionCommand]](command: C) -> C:
    """Class decorator that adds a subcommand to ``manage.py fiction``."""
    return registry.register(command)


def autodiscover() -> None:
    """Import every installed app's ``fiction_commands`` module, registering its commands."""
    autodiscover_modules(COMMANDS_MODULE)


def _path(command: type) -> str:
    return f"{command.__module__}.{command.__qualname__}"

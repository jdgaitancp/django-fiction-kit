"""Test subcommands, registered through the same autodiscovery a project would use."""

from django.core.management.base import CommandError, CommandParser

from fiction_kit.console import FictionCommand, register


@register
class GreetCommand(FictionCommand):
    name = "demo:greet"
    help = "Greet someone by name."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("person")
        parser.add_argument("--shout", action="store_true")

    def handle(self, **options: object) -> None:
        greeting = f"Hello, {options['person']}!"
        self.stdout.write(greeting.upper() if options["shout"] else greeting)


@register
class FailCommand(FictionCommand):
    name = "demo:fail"
    help = "Always fail."

    def handle(self, **options: object) -> None:
        raise CommandError("Demo failure.")


@register
class PingCommand(FictionCommand):
    name = "ping"
    help = "Reply with pong."

    def handle(self, **options: object) -> None:
        self.stdout.write("pong")

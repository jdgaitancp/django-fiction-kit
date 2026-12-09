from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError

from fiction_kit.console import CommandRegistry, FictionCommand


def make_command(command_name: str, command_help: str = "") -> type[FictionCommand]:
    class Command(FictionCommand):
        name = command_name
        help = command_help

        def handle(self, **options: object) -> None:
            """Not run by these tests."""

    return Command


def run_fiction(*args: str) -> str:
    stdout = StringIO()
    call_command("fiction", *args, stdout=stdout, no_color=True)
    return stdout.getvalue()


# --- Registry ---------------------------------------------------------------------------


def test_registered_command_can_be_looked_up_by_name() -> None:
    registry = CommandRegistry()
    command = make_command("queue:work")

    assert registry.register(command) is command
    assert registry.get("queue:work") is command
    assert registry.get("queue:nope") is None


def test_commands_are_listed_sorted_by_name() -> None:
    registry = CommandRegistry()
    for name in ["schedule:list", "list", "queue:work", "make:job"]:
        registry.register(make_command(name))

    assert [command.name for command in registry.commands()] == [
        "list",
        "make:job",
        "queue:work",
        "schedule:list",
    ]


def test_registering_a_name_twice_raises_naming_both_classes() -> None:
    registry = CommandRegistry()
    registry.register(make_command("queue:work"))

    with pytest.raises(ImproperlyConfigured, match=r"'queue:work'.*already registered") as error:
        registry.register(make_command("queue:work"))

    assert str(error.value).count("make_command.<locals>.Command") == 2


@pytest.mark.parametrize(
    "name", ["", "Queue:work", "queue:", ":work", "queue:work:now", "queue work", "1queue", "q_w"]
)
def test_invalid_command_names_are_rejected(name: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="name"):
        CommandRegistry().register(make_command(name))


def test_command_without_a_name_is_rejected() -> None:
    class Nameless(FictionCommand):
        def handle(self, **options: object) -> None:
            """Not run by this test."""

    with pytest.raises(ImproperlyConfigured, match="name"):
        CommandRegistry().register(Nameless)


def test_only_fiction_command_subclasses_can_be_registered() -> None:
    with pytest.raises(TypeError, match="FictionCommand"):
        CommandRegistry().register(object)  # type: ignore[type-var]  # the runtime guard under test


# --- Routing ----------------------------------------------------------------------------


def test_subcommand_receives_its_arguments_and_options() -> None:
    assert run_fiction("demo:greet", "Ada") == "Hello, Ada!\n"
    assert run_fiction("demo:greet", "Ada", "--shout") == "HELLO, ADA!\n"


def test_command_without_a_namespace_runs() -> None:
    assert run_fiction("ping") == "pong\n"


def test_missing_subcommand_argument_raises_command_error() -> None:
    with pytest.raises(CommandError, match="person"):
        run_fiction("demo:greet")


def test_unknown_subcommand_option_raises_command_error() -> None:
    with pytest.raises(CommandError, match="--loud"):
        run_fiction("demo:greet", "Ada", "--loud")


def test_errors_raised_by_a_subcommand_propagate() -> None:
    with pytest.raises(CommandError, match="Demo failure"):
        run_fiction("demo:fail")


def test_misspelled_subcommand_suggests_the_closest_one() -> None:
    with pytest.raises(
        CommandError, match=r"Unknown command 'demo:gret'\. Did you mean 'demo:greet'\?"
    ):
        run_fiction("demo:gret")


def test_unknown_subcommand_points_to_the_list_command() -> None:
    with pytest.raises(CommandError) as error:
        run_fiction("zzz")

    assert "Did you mean" not in str(error.value)
    assert "fiction list" in str(error.value)


# --- Listing ----------------------------------------------------------------------------


def test_list_groups_commands_by_namespace_with_their_help() -> None:
    lines = [line.rstrip() for line in run_fiction("list").splitlines()]

    available = lines.index("Available commands:")
    assert lines[available + 1 :] == [
        "  list                List all fiction commands.",
        "  ping                Reply with pong.",
        " demo",
        "  demo:fail           Always fail.",
        "  demo:greet          Greet someone by name.",
        " make",
        "  make:job            Create a new job class in an app's jobs package.",
        " queue",
        "  queue:failed        List all failed queue jobs.",
        "  queue:flush         Delete all failed queue jobs.",
        "  queue:forget        Delete a failed queue job.",
        "  queue:prune-failed  Delete failed queue jobs older than a number of hours.",
        "  queue:retry         Retry failed queue jobs.",
        "  queue:work          Start a Celery worker that processes queued jobs.",
    ]


def test_list_shows_usage() -> None:
    output = run_fiction("list")

    assert "Usage:" in output
    assert "fiction <command> [arguments]" in output


def test_bare_fiction_prints_the_command_list() -> None:
    assert run_fiction() == run_fiction("list")


# --- Command line -----------------------------------------------------------------------


def run_cli(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    """Run ``manage.py fiction <args>`` the way Django's CLI does, returning the exit code."""
    from fiction_kit.management.commands.fiction import Command

    try:
        Command().run_from_argv(["manage.py", "fiction", "--no-color", *args])
        code = 0
    except SystemExit as exit_:
        code = int(exit_.code or 0)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cli_runs_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli(capsys, "demo:greet", "Ada", "--shout") == (0, "HELLO, ADA!\n", "")


def test_cli_parse_error_prints_subcommand_usage_and_exits_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, _, err = run_cli(capsys, "demo:greet")

    assert code == 2
    assert "usage: manage.py fiction demo:greet" in err
    assert "person" in err


def test_cli_subcommand_help_shows_its_description(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run_cli(capsys, "demo:greet", "--help")

    assert code == 0
    assert "usage: manage.py fiction demo:greet" in out
    assert "Greet someone by name." in out
    assert "--shout" in out


def test_cli_unknown_subcommand_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run_cli(capsys, "demo:gret")

    assert code == 1
    assert "Did you mean 'demo:greet'?" in err
    assert "Run `manage.py fiction list`" in err

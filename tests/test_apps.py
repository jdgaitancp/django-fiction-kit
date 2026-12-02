import os
import subprocess
import sys
from io import StringIO

from django.apps import apps
from django.core.management import call_command

from fiction_kit.apps import FictionKitConfig


def test_app_is_registered_under_the_fiction_kit_label() -> None:
    config = apps.get_app_config("fiction_kit")

    assert isinstance(config, FictionKitConfig)
    assert config.verbose_name == "Fiction Kit"


def test_django_system_checks_pass_with_the_app_installed() -> None:
    output = StringIO()

    call_command("check", stdout=output)

    assert "no issues" in output.getvalue()


def test_django_setup_registers_run_job_with_any_celery_app() -> None:
    # A fresh interpreter, so nothing but django.setup() can have imported the task module:
    # a worker loads Django, not fiction_kit.queue.tasks.
    script = (
        "import django; django.setup()\n"
        "from celery import Celery\n"
        "print('fiction_kit.run_job' in Celery(set_as_current=False).tasks)\n"
    )

    completed = subprocess.run(  # noqa: S603  # fixed argv, no shell, no user input
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "tests.settings"},
    )

    assert completed.stdout.strip() == "True"

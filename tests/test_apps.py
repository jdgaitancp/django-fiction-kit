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


def test_the_queue_package_imports_before_django_is_set_up() -> None:
    # A project's proj/__init__.py imports proj/celery.py, which imports fiction_kit.queue,
    # before Django has loaded its apps: that import must not touch any model.
    script = (
        "from celery import Celery\n"
        "from fiction_kit.queue import configure_celery\n"
        "configure_celery(Celery(set_as_current=False))\n"
        "import django; django.setup()\n"
        "print('ready')\n"
    )

    completed = subprocess.run(  # noqa: S603  # fixed argv, no shell, no user input
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "DJANGO_SETTINGS_MODULE": "tests.settings"},
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "ready"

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

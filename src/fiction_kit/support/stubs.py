"""Write a class from a stub into an installed app, for the ``make:*`` commands."""

import keyword
import re
from importlib import resources
from pathlib import Path
from string import Template

from django.apps import apps

# PascalCase: also keeps names free of path separators and dots.
CLASS_NAME_PATTERN = re.compile(r"[A-Z][A-Za-z0-9]*")
STUBS_PACKAGE = "fiction_kit.stubs"


class StubError(Exception):
    """The class can't be generated; the message says why."""


def make_class(*, stub: str, class_name: str, app_label: str, package: str, force: bool) -> Path:
    """Render ``stub`` for ``class_name`` into ``<app>/<package>/<snake_name>.py`` and return
    the path. Creates the package if needed and never overwrites a file unless ``force``."""
    if not CLASS_NAME_PATTERN.fullmatch(class_name) or keyword.iskeyword(class_name):
        raise StubError(
            f"{class_name!r} isn't a valid class name: use PascalCase, e.g. ProcessPodcast."
        )
    package_dir = _app_path(app_label) / package
    if package_dir.with_suffix(".py").exists():
        raise StubError(
            f"{app_label} already has a {package}.py module; a {package}/ package beside it "
            f"would make imports ambiguous. Move {package}.py into {package}/ first."
        )
    target = package_dir / f"{snake_case(class_name)}.py"
    if target.exists() and not force:
        raise StubError(f"{target} already exists. Use --force to overwrite it.")
    package_dir.mkdir(exist_ok=True)
    (package_dir / "__init__.py").touch()
    template = resources.files(STUBS_PACKAGE).joinpath(stub).read_text(encoding="utf-8")
    target.write_text(Template(template).substitute(class_name=class_name), encoding="utf-8")
    return target


def snake_case(class_name: str) -> str:
    """``SendHTTPRequest`` -> ``send_http_request``."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", class_name)
    return words.lower()


def _app_path(app_label: str) -> Path:
    try:
        return Path(apps.get_app_config(app_label).path)
    except LookupError:
        labels = ", ".join(sorted(config.label for config in apps.get_app_configs()))
        raise StubError(f"No installed app {app_label!r}. Installed apps: {labels}.") from None

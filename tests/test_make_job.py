import importlib
import sys
from collections.abc import Iterator
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from fiction_kit.queue import Job

APP = "podcasts"


@pytest.fixture
def app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A throwaway installed app, so generated files never land in the repository."""
    path = tmp_path / APP
    path.mkdir()
    (path / "__init__.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    with override_settings(INSTALLED_APPS=[*settings.INSTALLED_APPS, APP]):
        yield path
    for name in [module for module in sys.modules if module.split(".")[0] == APP]:
        del sys.modules[name]


def make_job(*args: str) -> str:
    stdout = StringIO()
    call_command("fiction", "make:job", *args, stdout=stdout, no_color=True)
    return stdout.getvalue()


def test_creates_a_job_module_in_the_apps_jobs_package(app_dir: Path) -> None:
    output = make_job("ProcessPodcast", f"--app={APP}")

    created = app_dir / "jobs" / "process_podcast.py"
    assert created.is_file()
    assert (app_dir / "jobs" / "__init__.py").read_text() == ""
    assert str(created) in output


def test_the_generated_job_is_a_working_job(app_dir: Path) -> None:
    make_job("ProcessPodcast", f"--app={APP}")

    module = importlib.import_module(f"{APP}.jobs.process_podcast")
    job_class = module.ProcessPodcast
    assert issubclass(job_class, Job)
    job = job_class()
    job.handle()
    job.failed(RuntimeError("boom"))
    assert job.tries is None  # options are only suggested, commented out


def test_a_second_job_reuses_the_package(app_dir: Path) -> None:
    make_job("ProcessPodcast", f"--app={APP}")
    (app_dir / "jobs" / "__init__.py").write_text("# kept\n")

    make_job("SendReminder", f"--app={APP}")

    assert (app_dir / "jobs" / "send_reminder.py").is_file()
    assert (app_dir / "jobs" / "__init__.py").read_text() == "# kept\n"


@pytest.mark.parametrize(
    ("name", "module"),
    [
        ("ProcessPodcast", "process_podcast"),
        ("Sync", "sync"),
        ("SendHTTPRequest", "send_http_request"),
        ("Import2024Data", "import2024_data"),
    ],
)
def test_module_names_are_snake_case(app_dir: Path, name: str, module: str) -> None:
    make_job(name, f"--app={APP}")

    assert (app_dir / "jobs" / f"{module}.py").is_file()


def test_an_existing_job_is_not_overwritten(app_dir: Path) -> None:
    make_job("ProcessPodcast", f"--app={APP}")
    created = app_dir / "jobs" / "process_podcast.py"
    created.write_text("# my edits\n")

    with pytest.raises(CommandError, match="already exists.*--force"):
        make_job("ProcessPodcast", f"--app={APP}")

    assert created.read_text() == "# my edits\n"


def test_force_overwrites(app_dir: Path) -> None:
    make_job("ProcessPodcast", f"--app={APP}")
    created = app_dir / "jobs" / "process_podcast.py"
    created.write_text("# my edits\n")

    make_job("ProcessPodcast", f"--app={APP}", "--force")

    assert "class ProcessPodcast(Job)" in created.read_text()


def test_an_existing_jobs_module_is_not_shadowed(app_dir: Path) -> None:
    (app_dir / "jobs.py").write_text("# existing jobs\n")

    with pytest.raises(CommandError, match=r"jobs\.py"):
        make_job("ProcessPodcast", f"--app={APP}")

    assert not (app_dir / "jobs").exists()


@pytest.mark.parametrize(
    "name",
    [
        "processPodcast",
        "process_podcast",
        "Process-Podcast",
        "../Evil",
        "Evil/Path",
        "None",
        "True",
        "",
        "2Fast",
    ],
)
def test_invalid_class_names_are_rejected(app_dir: Path, name: str) -> None:
    with pytest.raises(CommandError, match="PascalCase"):
        make_job(name, f"--app={APP}")

    assert not (app_dir / "jobs").exists()


def test_app_is_required() -> None:
    with pytest.raises(CommandError, match="--app"):
        make_job("ProcessPodcast")


def test_an_unknown_app_lists_the_installed_ones() -> None:
    with pytest.raises(CommandError, match=r"No installed app 'podcast'.*testapp"):
        make_job("ProcessPodcast", "--app=podcast")


def test_make_job_is_listed() -> None:
    stdout = StringIO()
    call_command("fiction", "list", stdout=stdout, no_color=True)

    assert "make:job" in stdout.getvalue()

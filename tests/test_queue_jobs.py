import pytest

from fiction_kit.queue import Job

HANDLE = {"handle": lambda self: None}


def define_job(**attributes: object) -> type[Job]:
    """Define a Job subclass, which runs the class-definition checks."""
    return type("DefinedJob", (Job,), {**HANDLE, **attributes})


class PlainJob(Job):
    def handle(self) -> None:
        pass


def test_job_defaults_defer_to_the_worker_and_dispatch_after_commit() -> None:
    job = PlainJob()

    assert job.tries is None
    assert job.backoff == 0
    assert job.timeout is None
    assert job.max_exceptions is None
    assert job.queue is None
    assert job.connection is None
    assert job.after_commit is True
    assert job.retry_until() is None


def test_failed_does_nothing_by_default() -> None:
    PlainJob().failed(RuntimeError("boom"))


def test_a_job_must_define_handle() -> None:
    class NoHandle(Job):
        pass

    with pytest.raises(TypeError, match="handle"):
        NoHandle()  # type: ignore[abstract]  # the error under test


@pytest.mark.parametrize(
    "attributes",
    [
        {"tries": 0},
        {"tries": 5},
        {"backoff": 10},
        {"backoff": [1, 5, 10]},
        {"backoff": (0, 3)},
        {"timeout": 1},
        {"max_exceptions": 3},
        {"queue": "high"},
        {"connection": "rabbitmq"},
        {"after_commit": False},
    ],
)
def test_valid_options_are_accepted(attributes: dict[str, object]) -> None:
    job = define_job(**attributes)()

    for name, value in attributes.items():
        assert getattr(job, name) == value


@pytest.mark.parametrize(
    ("attributes", "error"),
    [
        ({"tries": -1}, ValueError),
        ({"tries": "3"}, TypeError),
        ({"tries": True}, TypeError),
        ({"tries": 1.5}, TypeError),
        ({"backoff": -1}, ValueError),
        ({"backoff": []}, ValueError),
        ({"backoff": [1, -2]}, ValueError),
        ({"backoff": "5"}, TypeError),
        ({"backoff": [1, "2"]}, TypeError),
        ({"backoff": None}, TypeError),
        ({"backoff": False}, TypeError),
        ({"timeout": 0}, ValueError),
        ({"timeout": -5}, ValueError),
        ({"timeout": "60"}, TypeError),
        ({"timeout": True}, TypeError),
        ({"max_exceptions": 0}, ValueError),
        ({"max_exceptions": "1"}, TypeError),
        ({"queue": ""}, ValueError),
        ({"queue": 5}, TypeError),
        ({"connection": ""}, ValueError),
        ({"connection": 5}, TypeError),
        ({"after_commit": "yes"}, TypeError),
        ({"after_commit": 1}, TypeError),
        ({"after_commit": None}, TypeError),
    ],
)
def test_invalid_options_fail_when_the_class_is_defined(
    attributes: dict[str, object], error: type[Exception]
) -> None:
    (name,) = attributes

    with pytest.raises(error, match=rf"DefinedJob\.{name}"):
        define_job(**attributes)


def test_options_are_checked_on_every_subclass() -> None:
    parent = define_job(tries=3)

    with pytest.raises(ValueError, match="tries"):
        type("Child", (parent,), {"tries": -1})

import enum

import pytest

from fiction_kit.support.importing import (
    ImportPathError,
    class_path,
    import_class,
    import_object,
    parse_path,
)
from tests.testapp import jobs
from tests.testapp.jobs import SendWelcome


class Outer:
    class Inner:
        pass


def test_class_path_is_module_and_qualified_name() -> None:
    assert class_path(Outer.Inner, kind="Thing") == "tests.test_support_importing:Outer.Inner"


def test_class_path_rejects_classes_defined_in_a_function() -> None:
    class Local:
        pass

    with pytest.raises(TypeError, match=r"Thing .*Local must be importable"):
        class_path(Local, kind="Thing")


def test_import_class_returns_the_class_for_a_path() -> None:
    assert import_class("tests.test_support_importing:Outer.Inner", object, kind="Thing") is (
        Outer.Inner
    )


def test_import_class_round_trips_class_path() -> None:
    path = class_path(SendWelcome, kind="Job")

    assert import_class(path, SendWelcome, kind="Job") is SendWelcome


@pytest.mark.parametrize(
    "path",
    [
        pytest.param("Outer", id="no-separator"),
        pytest.param(":Outer", id="no-module"),
        pytest.param("tests.test_support_importing:", id="no-qualname"),
        pytest.param("a:b:c", id="two-separators"),
        pytest.param("tests.no_such_module:Outer", id="missing-module"),
        pytest.param("tests.test_support_importing:Missing", id="missing-attribute"),
        pytest.param("tests.test_support_importing:pytest", id="not-a-class"),
    ],
)
def test_import_class_rejects_bad_paths(path: str) -> None:
    with pytest.raises(ImportPathError):
        import_class(path, object, kind="Thing")


def test_import_class_rejects_classes_of_the_wrong_base() -> None:
    with pytest.raises(ImportPathError, match="subclass of Enum"):
        import_class("tests.testapp.jobs:NotAJob", enum.Enum, kind="Enum")


def test_import_path_error_is_a_value_error() -> None:
    assert issubclass(ImportPathError, ValueError)


def test_import_object_returns_any_attribute() -> None:
    assert import_object("tests.test_support_importing:Outer", kind="Thing") is Outer
    assert import_object("tests.testapp.jobs:handled", kind="Thing") is jobs.handled


@pytest.mark.parametrize(
    "path",
    ["Outer", ":Outer", "tests.test_support_importing:", "a:b:c"],
)
def test_parse_path_rejects_malformed_paths_without_importing(path: str) -> None:
    with pytest.raises(ImportPathError, match="module:Qualname"):
        parse_path(path, kind="Thing")


def test_parse_path_splits_module_and_qualname() -> None:
    assert parse_path("no.such.module:app", kind="Thing") == ("no.such.module", "app")

"""Refer to classes and objects by an importable ``module:Qualname`` path, and load them.

Payloads name classes this way (enums, jobs); settings name objects this way (the project's
Celery app). Loading a path imports its module, so only load paths from settings or from
payloads whose signature has been verified.
"""

import importlib

PATH_SEPARATOR = ":"


class ImportPathError(ValueError):
    """A path is malformed, can't be imported, or names the wrong kind of object."""


def class_path(cls: type, *, kind: str) -> str:
    """Return ``cls`` as ``module:Qualname``. Raises ``TypeError`` for classes defined inside
    a function, which can't be imported again. ``kind`` names the class in messages."""
    if "<locals>" in cls.__qualname__:
        raise TypeError(f"{kind} {cls.__qualname__} must be importable: define it at module level.")
    return f"{cls.__module__}{PATH_SEPARATOR}{cls.__qualname__}"


def parse_path(path: str, *, kind: str) -> tuple[str, str]:
    """Split ``module:Qualname`` without importing anything. Raises ``ImportPathError``."""
    module_name, separator, qualname = path.partition(PATH_SEPARATOR)
    if not separator or not module_name or not qualname or PATH_SEPARATOR in qualname:
        raise ImportPathError(f"{kind} path {path!r} must look like 'module:Qualname'.")
    return module_name, qualname


def import_object(path: str, *, kind: str) -> object:
    """Import and return the object ``path`` names. Raises ``ImportPathError``."""
    module_name, qualname = parse_path(path, kind=kind)
    try:
        target: object = importlib.import_module(module_name)
        for attribute in qualname.split("."):
            target = getattr(target, attribute)
    except (ImportError, AttributeError):
        raise ImportPathError(f"{kind} {path} can't be imported.") from None
    return target


def import_class[T](path: str, base: type[T], *, kind: str) -> type[T]:
    """Import the class ``path`` names and check it subclasses ``base``. Raises
    ``ImportPathError`` otherwise. ``kind`` names the class in messages."""
    target = import_object(path, kind=kind)
    if not (isinstance(target, type) and issubclass(target, base)):
        raise ImportPathError(f"{kind} path {path} doesn't point to a subclass of {base.__name__}.")
    return target

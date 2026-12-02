"""Celery settings Fiction Kit relies on, applied to the project's own Celery app."""

from collections.abc import Mapping
from types import MappingProxyType

# Never pickle: a pickled message can run arbitrary code in the worker. Results are JSON
# too, so a compromised result backend can't do the same to the process reading them.
JSON_ONLY: Mapping[str, object] = MappingProxyType(
    {
        "task_serializer": "json",
        "result_serializer": "json",
        "accept_content": ["json"],
        "result_accept_content": ["json"],
    }
)

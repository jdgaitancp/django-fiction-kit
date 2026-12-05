"""Laravel-style queued jobs, run by Celery. See ``docs/adr/0001-celery-integration.md``."""

from fiction_kit.queue.celery_config import configure_celery
from fiction_kit.queue.dispatch import Delay, PendingDispatch
from fiction_kit.queue.jobs import Job
from fiction_kit.queue.unique import ShouldBeUnique, ShouldBeUniqueUntilProcessing

__all__ = [
    "Delay",
    "Job",
    "PendingDispatch",
    "ShouldBeUnique",
    "ShouldBeUniqueUntilProcessing",
    "configure_celery",
]

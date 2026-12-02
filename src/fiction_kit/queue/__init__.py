"""Laravel-style queued jobs, run by Celery. See ``docs/adr/0001-celery-integration.md``."""

from fiction_kit.queue.celery_config import configure_celery
from fiction_kit.queue.jobs import Job

__all__ = ["Job", "configure_celery"]

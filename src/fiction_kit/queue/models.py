"""``fiction_failed_jobs``: Laravel's ``failed_jobs`` table."""

import uuid

from django.db import models
from django.utils import timezone


class FailedJob(models.Model):
    """A job that failed for good: out of attempts, past its deadline, or unrunnable.

    ``payload`` is the message exactly as the worker received it, so it can be retried. It
    holds the job's attributes, which may be personal data: never log or display it.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    connection = models.TextField()
    queue = models.TextField()
    payload = models.TextField()
    exception = models.TextField()
    """The exception's class, message and traceback."""
    failed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        app_label = "fiction_kit"
        db_table = "fiction_failed_jobs"
        ordering = ("-failed_at",)

    def __str__(self) -> str:
        # Never the payload: str() ends up in logs and admin pages.
        return f"Failed job {self.pk} ({self.connection}/{self.queue})"

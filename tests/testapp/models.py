"""Models used only by the test suite."""

import uuid

from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField(blank=True)

    def __str__(self) -> str:
        return self.name


class Document(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=100)

    def __str__(self) -> str:
        return self.title


class ActiveOnlyManager(models.Manager["Subscription"]):
    def get_queryset(self) -> models.QuerySet["Subscription"]:
        return super().get_queryset().filter(active=True)


class Subscription(models.Model):
    active = models.BooleanField(default=True)

    # The default manager hides inactive rows; the codec must still find them.
    objects = ActiveOnlyManager()

    def __str__(self) -> str:
        return f"Subscription {self.pk}"

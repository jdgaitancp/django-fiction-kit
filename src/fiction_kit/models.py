"""Django loads an app's models from here; each feature keeps its own models module."""

from fiction_kit.queue.models import FailedJob

__all__ = ["FailedJob"]

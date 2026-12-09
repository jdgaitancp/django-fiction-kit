from django.apps import AppConfig


class FictionKitConfig(AppConfig):
    name = "fiction_kit"
    label = "fiction_kit"
    verbose_name = "Fiction Kit"

    def ready(self) -> None:
        # Validate FICTION at startup so a bad config fails fast, not on the first dispatch.
        from fiction_kit.conf import get_config

        get_config()

        # Register run_job wherever Django runs. Celery's autodiscover_tasks() only looks
        # for <app>.tasks, and a worker that can't find the task drops every job.
        import fiction_kit.queue.tasks  # noqa: F401

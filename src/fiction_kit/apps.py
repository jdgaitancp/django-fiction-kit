from django.apps import AppConfig


class FictionKitConfig(AppConfig):
    name = "fiction_kit"
    label = "fiction_kit"
    verbose_name = "Fiction Kit"

    def ready(self) -> None:
        # Validate FICTION at startup so a bad config fails fast, not on the first dispatch.
        from fiction_kit.conf import get_config

        get_config()

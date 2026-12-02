import dataclasses
from typing import Any

import pytest
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from fiction_kit.conf import SECTION_NAMES, get_config


def test_missing_fiction_setting_gives_empty_defaults_for_every_section() -> None:
    assert not hasattr(settings, "FICTION"), "tests/settings.py must not define FICTION"

    config = get_config()

    for name in ("broadcast", "mail", "schedule"):
        assert dict(getattr(config, name)) == {}
    # The queue section has its own schema and defaults to one sync connection.
    assert config.queue.default == "sync"


def test_configured_sections_are_exposed_and_missing_ones_default_to_empty() -> None:
    fiction = {"mail": {"default": "smtp"}, "schedule": {"timezone": "America/Managua"}}

    with override_settings(FICTION=fiction):
        config = get_config()

    assert config.mail["default"] == "smtp"
    assert config.schedule["timezone"] == "America/Managua"
    assert dict(config.broadcast) == {}


@pytest.mark.parametrize("fiction", [None, [], "queue", 42])
def test_fiction_that_is_not_a_dict_is_rejected(fiction: object) -> None:
    with (
        override_settings(FICTION=fiction),
        pytest.raises(ImproperlyConfigured, match=r"FICTION must be a dict, got"),
    ):
        get_config()


@pytest.mark.parametrize("section", SECTION_NAMES)
def test_section_that_is_not_a_dict_is_rejected(section: str) -> None:
    with (
        override_settings(FICTION={section: ["not", "a", "dict"]}),
        pytest.raises(
            ImproperlyConfigured, match=rf"FICTION\['{section}'\] must be a dict, got list"
        ),
    ):
        get_config()


def test_misspelled_key_is_rejected_with_a_suggestion() -> None:
    with (
        override_settings(FICTION={"queues": {}}),
        pytest.raises(
            ImproperlyConfigured, match=r"Unknown key 'queues' in FICTION\. Did you mean 'queue'\?"
        ),
    ):
        get_config()


def test_unknown_key_without_a_close_match_lists_the_valid_keys() -> None:
    with override_settings(FICTION={"zzz": {}}), pytest.raises(ImproperlyConfigured) as error:
        get_config()

    message = str(error.value)
    assert "Did you mean" not in message
    assert "Valid keys: broadcast, mail, queue, schedule." in message


def test_non_string_key_is_rejected() -> None:
    with (
        override_settings(FICTION={1: {}}),
        pytest.raises(ImproperlyConfigured, match="Unknown key 1 in FICTION"),
    ):
        get_config()


@pytest.mark.parametrize("fiction", [{"mail": "smtp://user:topsecret@host"}, ["topsecret"]])
def test_error_messages_never_include_configured_values(fiction: Any) -> None:
    with override_settings(FICTION=fiction), pytest.raises(ImproperlyConfigured) as error:
        get_config()

    assert "topsecret" not in str(error.value)


def test_config_is_immutable() -> None:
    with override_settings(FICTION={"schedule": {"timezone": "UTC"}}):
        config = get_config()

    with pytest.raises(dataclasses.FrozenInstanceError):
        config.schedule = {}  # type: ignore[misc]  # asserting the runtime guard mypy also enforces
    with pytest.raises(TypeError):
        config.schedule["timezone"] = "x"  # type: ignore[index]  # same: read-only mapping


def test_config_is_isolated_from_later_changes_to_the_settings_dict() -> None:
    fiction = {"schedule": {"options": {"host": "a"}}}

    with override_settings(FICTION=fiction):
        config = get_config()
        fiction["schedule"]["options"]["host"] = "b"

    assert config.schedule["options"] == {"host": "a"}


def test_config_is_cached_between_calls() -> None:
    with override_settings(FICTION={"queue": {}}):
        assert get_config() is get_config()


def test_cache_resets_when_fiction_setting_changes() -> None:
    with override_settings(FICTION={"schedule": {"timezone": "UTC"}}):
        assert get_config().schedule["timezone"] == "UTC"
        with override_settings(FICTION={"schedule": {"timezone": "America/Managua"}}):
            assert get_config().schedule["timezone"] == "America/Managua"
        assert get_config().schedule["timezone"] == "UTC"


def test_invalid_config_fails_at_app_startup() -> None:
    app_config = apps.get_app_config("fiction_kit")

    with override_settings(FICTION={"queues": {}}), pytest.raises(ImproperlyConfigured):
        app_config.ready()

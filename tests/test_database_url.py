import pytest
from django.core.exceptions import ImproperlyConfigured

from tests.database_url import parse_database_url


def test_full_url_maps_to_a_postgresql_database_setting() -> None:
    config = parse_database_url("postgres://fiction:secret@db.internal:6543/fiction_kit")

    assert config == {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "fiction_kit",
        "USER": "fiction",
        "PASSWORD": "secret",
        "HOST": "db.internal",
        "PORT": "6543",
    }


def test_postgresql_scheme_is_accepted_too() -> None:
    config = parse_database_url("postgresql://localhost/fiction_kit")

    assert config["ENGINE"] == "django.db.backends.postgresql"


def test_missing_credentials_and_port_are_left_empty_for_libpq_defaults() -> None:
    config = parse_database_url("postgres://localhost/fiction_kit")

    assert config["USER"] == ""
    assert config["PASSWORD"] == ""
    assert config["PORT"] == ""


def test_percent_encoded_credentials_are_decoded() -> None:
    config = parse_database_url("postgres://us%40er:p%40ss%2Fw%3Ard@localhost/fiction_kit")

    assert config["USER"] == "us@er"
    assert config["PASSWORD"] == "p@ss/w:rd"


@pytest.mark.parametrize(
    "url",
    ["sqlite:///db.sqlite3", "mysql://localhost/fiction_kit", "localhost/fiction_kit"],
)
def test_non_postgresql_urls_are_rejected(url: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="must use the postgres"):
        parse_database_url(url)


@pytest.mark.parametrize("url", ["postgres://localhost", "postgres://localhost/"])
def test_url_without_a_database_name_is_rejected(url: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="database name"):
        parse_database_url(url)


@pytest.mark.parametrize("url", ["postgres://localhost:abc/fiction_kit", "postgres://h:99999/db"])
def test_invalid_port_is_rejected(url: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="port"):
        parse_database_url(url)


def test_query_options_are_rejected_instead_of_silently_ignored() -> None:
    with pytest.raises(ImproperlyConfigured, match="query options"):
        parse_database_url("postgres://localhost/fiction_kit?sslmode=require")


def test_error_messages_never_include_the_password() -> None:
    with pytest.raises(ImproperlyConfigured) as error:
        parse_database_url("postgres://fiction:topsecret@localhost/fiction_kit?sslmode=require")

    assert "topsecret" not in str(error.value)

"""Turn a ``DATABASE_URL`` into a Django ``DATABASES`` entry for the test suite.

Kept in-house instead of adding ``dj-database-url``: the suite only ever needs PostgreSQL.
"""

from urllib.parse import unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured

POSTGRES_SCHEMES = frozenset({"postgres", "postgresql"})
POSTGRES_ENGINE = "django.db.backends.postgresql"


def parse_database_url(url: str) -> dict[str, str]:
    """Return the Django database settings for a ``postgres://`` URL.

    Error messages never echo the URL, because it may contain a password.
    """
    parts = urlsplit(url)
    if parts.scheme not in POSTGRES_SCHEMES:
        raise ImproperlyConfigured(
            "DATABASE_URL must use the postgres:// or postgresql:// scheme; "
            "django-fiction-kit only supports PostgreSQL."
        )
    name = unquote(parts.path.removeprefix("/"))
    if not name:
        raise ImproperlyConfigured("DATABASE_URL must include a database name.")
    if parts.query:
        raise ImproperlyConfigured("DATABASE_URL query options are not supported.")
    try:
        port = parts.port
    except ValueError as error:
        # Chain the cause but keep the message free of URL contents.
        raise ImproperlyConfigured("DATABASE_URL has an invalid port.") from error
    return {
        "ENGINE": POSTGRES_ENGINE,
        "NAME": name,
        "USER": unquote(parts.username or ""),
        "PASSWORD": unquote(parts.password or ""),
        "HOST": parts.hostname or "",
        "PORT": str(port) if port else "",
    }

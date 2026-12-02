"""Minimal Django settings for the django-fiction-kit test suite (never used in production)."""

import os

from tests.database_url import parse_database_url

# Matches a local PostgreSQL (e.g. Postgres.app) with the OS user; CI sets DATABASE_URL.
DEFAULT_DATABASE_URL = "postgres://localhost:5432/fiction_kit"

SECRET_KEY = "fiction-kit-tests-only"
DEBUG = False
USE_TZ = True
INSTALLED_APPS = ["fiction_kit"]
DATABASES = {"default": parse_database_url(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))}

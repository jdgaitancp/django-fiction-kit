"""Minimal Django settings for the django-fiction-kit test suite (never used in production)."""

import os

from tests.database_url import parse_database_url

# Matches a local PostgreSQL (e.g. Postgres.app) with the OS user; CI sets DATABASE_URL.
DEFAULT_DATABASE_URL = "postgres://localhost:5432/fiction_kit"

SECRET_KEY = "fiction-kit-tests-only"
DEBUG = False
USE_TZ = True
# Django 6.0's default; set explicitly so Django 5.2 doesn't warn (models.W042).
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
INSTALLED_APPS = ["fiction_kit", "tests.testapp"]
DATABASES = {"default": parse_database_url(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))}

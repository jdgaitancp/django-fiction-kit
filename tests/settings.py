"""Minimal Django settings for the django-fiction-kit test suite (never used in production)."""

SECRET_KEY = "fiction-kit-tests-only"
DEBUG = False
USE_TZ = True
INSTALLED_APPS = ["fiction_kit"]
# No database yet: Sprint 0 adds the PostgreSQL test database (task S0-02 in docs/PLAN.md).
DATABASES: dict[str, dict[str, str]] = {}

import pytest
from django.db import connection


@pytest.mark.django_db
def test_test_suite_runs_against_postgresql() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        row = cursor.fetchone()

    assert connection.vendor == "postgresql"
    assert row == (1,)

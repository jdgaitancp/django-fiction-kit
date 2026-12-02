"""The test suite's Celery app, shaped like a project's ``proj/celery.py``."""

from celery import Celery

from fiction_kit.queue import configure_celery

# Not the current app, so importing it doesn't change which app other tests publish through.
app = Celery("fiction-kit-tests", set_as_current=False)
configure_celery(app)

not_an_app = object()

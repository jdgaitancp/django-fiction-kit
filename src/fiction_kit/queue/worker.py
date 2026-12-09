"""``queue:work``: start a Celery worker the way ``php artisan queue:work`` starts one.

Laravel's flags are translated to Celery's; see the queues docs for the ones Celery can't
honour exactly.
"""

from dataclasses import dataclass

from celery import Celery

from fiction_kit import conf
from fiction_kit.queue.celery_config import (
    DEFAULT_TIMEOUT_SETTING,
    DEFAULT_TRIES_SETTING,
    JSON_ONLY,
    apply_connection,
    hard_time_limit,
)
from fiction_kit.queue.config import ConnectionConfig
from fiction_kit.support.importing import ImportPathError, import_object

# Laravel's queue:work defaults.
DEFAULT_TIMEOUT = 60
DEFAULT_WORKER_TRIES = 1
LOG_LEVEL = "INFO"


class WorkerError(Exception):
    """The worker can't start; the message says why and how to fix it."""


@dataclass(frozen=True, slots=True)
class WorkerOptions:
    connection: str | None = None
    queues: tuple[str, ...] = ()
    """Empty means the connection's own queue."""
    concurrency: int | None = None
    """``None`` leaves Celery's default (one process per CPU)."""
    timeout: int = DEFAULT_TIMEOUT
    """Seconds per job that doesn't set ``timeout``; ``0`` means no limit."""
    tries: int = DEFAULT_WORKER_TRIES
    """Attempts for jobs that don't set ``tries``; ``0`` means retry forever."""
    max_jobs: int | None = None
    """Jobs a worker process runs before it's replaced."""


@dataclass(frozen=True, slots=True)
class PreparedWorker:
    app: Celery
    connection: ConnectionConfig
    queues: tuple[str, ...]
    argv: list[str]


def prepare_worker(options: WorkerOptions) -> PreparedWorker:
    """Load the project's Celery app, point it at the connection, and build the worker's
    arguments. Raises ``WorkerError`` if any of that isn't possible."""
    queue_config = conf.get_config().queue
    try:
        connection = queue_config.connection(options.connection)
    except ValueError as error:
        raise WorkerError(str(error)) from None
    if connection.driver == "sync":
        raise WorkerError(
            f"Connection {connection.name!r} uses the sync driver: its jobs run when they're "
            "dispatched, so there's nothing for a worker to do."
        )
    app = _load_celery_app(queue_config.celery_app)
    # Same guarantees as configure_celery(), for the chosen connection.
    app.conf.update(JSON_ONLY)
    apply_connection(app, connection)
    app.conf.update(
        {DEFAULT_TRIES_SETTING: options.tries, DEFAULT_TIMEOUT_SETTING: options.timeout}
    )
    queues = options.queues or (connection.queue,)
    return PreparedWorker(app, connection, queues, _argv(options, queues))


def _load_celery_app(path: str | None) -> Celery:
    if path is None:
        raise WorkerError(
            "Set FICTION['queue']['celery_app'] to your Celery app, e.g. 'proj.celery:app', "
            "to run a worker."
        )
    try:
        app = import_object(path, kind="Celery app")
    except ImportPathError as error:
        raise WorkerError(str(error)) from None
    if not isinstance(app, Celery):
        raise WorkerError(f"FICTION['queue']['celery_app'] ({path}) isn't a Celery app.")
    return app


def _argv(options: WorkerOptions, queues: tuple[str, ...]) -> list[str]:
    argv = ["worker", f"--loglevel={LOG_LEVEL}", f"--queues={','.join(queues)}"]
    if options.concurrency is not None:
        argv.append(f"--concurrency={options.concurrency}")
    if options.timeout:
        argv += [
            f"--soft-time-limit={options.timeout}",
            f"--time-limit={hard_time_limit(options.timeout)}",
        ]
    if options.max_jobs is not None:
        # Laravel stops the worker after N jobs; Celery replaces the process instead.
        argv.append(f"--max-tasks-per-child={options.max_jobs}")
    return argv

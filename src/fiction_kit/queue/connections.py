"""Queue connections: where a dispatched job's token goes.

A broker connection publishes ``fiction_kit.run_job`` through the project's Celery app; the
sync connection runs the job immediately in this process, like Laravel's ``sync`` driver.
"""

import datetime
from dataclasses import dataclass

from celery import Celery, current_app

from fiction_kit import conf
from fiction_kit.queue import execution
from fiction_kit.queue.config import ConnectionConfig
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME


@dataclass(frozen=True, slots=True)
class SyncConnection:
    config: ConnectionConfig

    def send(
        self,
        token: str,
        *,
        queue: str | None = None,
        countdown: float | None = None,
        eta: datetime.datetime | None = None,
        label: str | None = None,
    ) -> None:
        """Run the job now, ignoring any delay, like Laravel's sync driver. The job's
        exceptions reach the caller."""
        execution.run(token)


@dataclass(frozen=True, slots=True)
class BrokerConnection:
    config: ConnectionConfig
    app: Celery

    def send(
        self,
        token: str,
        *,
        queue: str | None = None,
        countdown: float | None = None,
        eta: datetime.datetime | None = None,
        label: str | None = None,
    ) -> None:
        """Publish the job to this connection's broker, on ``queue`` or the connection's.
        ``label`` is what monitoring tools show instead of ``fiction_kit.run_job``."""
        target_queue = queue or self.config.queue
        url = self.config.url
        if url == self.app.conf.broker_url:
            # The app's own broker: reuse its connection pool.
            self.app.send_task(
                RUN_JOB_TASK_NAME,
                args=(token,),
                queue=target_queue,
                countdown=countdown,
                eta=eta,
                shadow=label,
            )
            return
        with self.app.connection_for_write(
            url, transport_options=self.config.transport_options()
        ) as connection:
            self.app.send_task(
                RUN_JOB_TASK_NAME,
                args=(token,),
                queue=target_queue,
                countdown=countdown,
                eta=eta,
                shadow=label,
                connection=connection,
            )


type Connection = SyncConnection | BrokerConnection


def get_connection(name: str | None = None, *, app: Celery | None = None) -> Connection:
    """Return the named connection, or the default one. ``app`` defaults to Celery's current
    app, i.e. the project's. Raises ``ValueError`` for an unknown name."""
    config = conf.get_config().queue.connection(name)
    if config.driver == "sync":
        return SyncConnection(config)
    return BrokerConnection(config, app if app is not None else current_app)

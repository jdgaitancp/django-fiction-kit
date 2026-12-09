"""Queue connections: where a dispatched job's token goes.

A broker connection publishes ``fiction_kit.run_job`` through the project's Celery app; the
sync connection runs the job immediately in this process, like Laravel's ``sync`` driver.
"""

import datetime
from dataclasses import dataclass

from celery import Celery, current_app
from kombu import Connection as KombuConnection

from fiction_kit import conf
from fiction_kit.queue import execution
from fiction_kit.queue.config import ConnectionConfig
from fiction_kit.queue.failed import Origin
from fiction_kit.queue.tasks import RUN_JOB_TASK_NAME


@dataclass(frozen=True, slots=True)
class SendOptions:
    queue: str | None = None
    """Overrides the connection's queue."""
    countdown: float | None = None
    eta: datetime.datetime | None = None
    label: str | None = None
    """What monitoring tools show instead of ``fiction_kit.run_job``."""
    soft_time_limit: int | None = None
    time_limit: int | None = None


@dataclass(frozen=True, slots=True)
class SyncConnection:
    config: ConnectionConfig

    def send(self, token: str, options: SendOptions = SendOptions()) -> None:  # noqa: B008  # frozen, so a shared default is safe
        """Run the job now, ignoring delays and time limits, like Laravel's sync driver. The
        job's exceptions reach the caller, and it isn't retried."""
        execution.run(token, origin=Origin.for_connection(self.config, options.queue))


@dataclass(frozen=True, slots=True)
class BrokerConnection:
    config: ConnectionConfig
    app: Celery

    def send(self, token: str, options: SendOptions = SendOptions()) -> None:  # noqa: B008  # frozen, so a shared default is safe
        """Publish the job to this connection's broker."""
        url = self.config.url
        if url == self.app.conf.broker_url:
            # The app's own broker: reuse its connection pool.
            self._publish(token, options, connection=None)
            return
        with self.app.connection_for_write(
            url, transport_options=self.config.transport_options()
        ) as connection:
            self._publish(token, options, connection=connection)

    def _publish(
        self, token: str, options: SendOptions, *, connection: KombuConnection | None
    ) -> None:
        self.app.send_task(
            RUN_JOB_TASK_NAME,
            args=(token,),
            queue=options.queue or self.config.queue,
            countdown=options.countdown,
            eta=options.eta,
            shadow=options.label,
            soft_time_limit=options.soft_time_limit,
            time_limit=options.time_limit,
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

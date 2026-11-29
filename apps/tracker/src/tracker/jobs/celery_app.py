import os
from urllib.parse import quote
from uuid import UUID

from celery import Celery
from kombu.connection import Connection
from kombu.entity import Queue

TASK_NAME = "tracker.check_position.v2"
QUEUE_NAME = os.environ.get("TRACKER_CHECK_QUEUE", "tracking.fake.v2")


def broker_url() -> str:
    user = quote(os.environ["RABBITMQ_USER"], safe="")
    password = quote(os.environ["RABBITMQ_PASSWORD"], safe="")
    host = os.environ.get("RABBITMQ_HOST", "rabbitmq")
    return f"pyamqp://{user}:{password}@{host}:5672//"


app = Celery("positiontracker", broker=broker_url(), include=[f"{__package__}.worker"])
app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    task_queues=[Queue(QUEUE_NAME, durable=True)],  # type: ignore[no-untyped-call]
    task_default_queue=QUEUE_NAME,
    task_create_missing_queues=False,
    task_default_delivery_mode="persistent",
    task_ignore_result=True,
    task_publish_retry=False,
    broker_transport_options={"confirm_publish": True},
    broker_connection_timeout=5,
    broker_connection_retry_on_startup=True,
    worker_prefetch_multiplier=1,
    worker_pool="prefork",
    worker_concurrency=2,
    task_acks_late=True,
    task_acks_on_failure=True,
    task_acks_on_timeout=True,
    task_reject_on_worker_lost=False,
    task_soft_time_limit=10,
    task_time_limit=15,
)


class PublishReturned(Exception):
    pass


class CheckPublisher:
    def __init__(self, connection: Connection) -> None:
        self.producer = app.amqp.Producer(connection, on_return=self.on_return)

    @staticmethod
    def on_return(*_details: object) -> None:
        raise PublishReturned

    def __call__(self, check_id: UUID, attempt_no: int) -> None:
        app.send_task(
            TASK_NAME,
            args=[str(check_id), attempt_no],
            producer=self.producer,
            mandatory=True,
            timeout=5,
            confirm_timeout=5,
        )

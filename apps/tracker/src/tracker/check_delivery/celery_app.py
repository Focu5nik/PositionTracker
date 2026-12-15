import os
from urllib.parse import quote

from celery import Celery
from kombu.entity import Queue
from pamqp.common import FieldTable

from apps.tracker_contract.catalog import CatalogCode

from ..jobs.outbox import DeliveryRoute
from ..projects.runs.policy import QueueClass

TASK_NAME = "tracker.check_position.v3"
QUEUE_PREFIX = os.environ.get("TRACKER_CHECK_QUEUE_PREFIX", "tracking.v3")
DEAD_QUEUE = f"{QUEUE_PREFIX}.dead"
ROUTES = tuple(
    DeliveryRoute(catalog, queue_class)
    for catalog in CatalogCode
    for queue_class in QueueClass
)
CHECK_QUEUE_ARGUMENTS: FieldTable = {
    "x-queue-type": "quorum",
    "x-delivery-limit": 3,
    "x-dead-letter-exchange": "",
    "x-dead-letter-routing-key": DEAD_QUEUE,
}


def queue_name(route: DeliveryRoute) -> str:
    return f"{QUEUE_PREFIX}.{route.catalog}.{route.queue_class}"


dead_queue = Queue(DEAD_QUEUE, durable=True)  # type: ignore[no-untyped-call]


def broker_url(scheme: str = "pyamqp") -> str:
    user = quote(os.environ["RABBITMQ_USER"], safe="")
    password = quote(os.environ["RABBITMQ_PASSWORD"], safe="")
    host = os.environ.get("RABBITMQ_HOST", "rabbitmq")
    return f"{scheme}://{user}:{password}@{host}:5672/%2F"


app = Celery("positiontracker", broker=broker_url(), include=[f"{__package__}.worker"])
app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    task_queues=[
        Queue(  # type: ignore[no-untyped-call]
            queue_name(route),
            durable=True,
            queue_arguments=CHECK_QUEUE_ARGUMENTS,
        )
        for route in ROUTES
    ],
    task_default_queue=queue_name(ROUTES[0]),
    task_create_missing_queues=False,
    task_default_delivery_mode="persistent",
    task_ignore_result=True,
    task_publish_retry=False,
    broker_transport_options={"confirm_publish": True},
    broker_connection_timeout=5,
    broker_connection_retry_on_startup=True,
    worker_prefetch_multiplier=1,
    worker_pool="prefork",
    worker_concurrency=1,
    task_acks_late=True,
    task_acks_on_failure=True,
    task_acks_on_timeout=False,
    task_reject_on_worker_lost=True,
    task_soft_time_limit=10,
    task_time_limit=15,
)

import json
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import uuid4

import aio_pika
from aio_pika.abc import AbstractChannel
from aio_pika.exceptions import AMQPError
from pamqp.commands import Basic

from apps.tracker_contract.catalog import CatalogCode

from ..jobs.outbox import DeliveryCommand, DeliveryRoute
from ..projects.runs.policy import QueueClass

BROKER_TIMEOUT = 5


class PublishUnconfirmed(Exception):
    pass


class CheckPublisher:
    def __init__(self, channel: AbstractChannel) -> None:
        self.channel = channel

    async def ready_count(self, route: DeliveryRoute) -> int:
        from .celery_app import queue_name

        queue = await self.channel.declare_queue(
            queue_name(route), passive=True, timeout=BROKER_TIMEOUT
        )
        count = queue.declaration_result.message_count
        if count is None:
            raise AMQPError("Queue depth missing from declare-ok")
        return count

    async def publish(self, command: DeliveryCommand) -> None:
        from .celery_app import TASK_NAME, app, queue_name

        task_id = str(uuid4())
        task = app.amqp.create_task_message(
            task_id,
            TASK_NAME,
            args=[str(command.check_id), command.attempt_no, command.delivery_no],
            ignore_result=True,
        )
        message = aio_pika.Message(
            json.dumps(task.body).encode("utf-8"),
            headers=task.headers,
            content_type="application/json",
            content_encoding="utf-8",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            correlation_id=task_id,
            message_id=task_id,
            reply_to=task.properties["reply_to"],
        )
        confirmation = await self.channel.default_exchange.publish(
            message, queue_name(command.route), mandatory=True, timeout=BROKER_TIMEOUT
        )
        if not isinstance(confirmation, Basic.Ack):
            raise PublishUnconfirmed


@asynccontextmanager
async def connect_publisher(catalog: CatalogCode) -> AsyncGenerator[CheckPublisher]:
    from .celery_app import CHECK_QUEUE_ARGUMENTS, DEAD_QUEUE, broker_url, queue_name

    async with await aio_pika.connect(
        broker_url("amqp"), timeout=BROKER_TIMEOUT
    ) as connection:
        async with connection.channel(
            publisher_confirms=True, on_return_raises=True
        ) as channel:
            await channel.declare_queue(
                DEAD_QUEUE, durable=True, timeout=BROKER_TIMEOUT
            )
            for queue_class in QueueClass:
                await channel.declare_queue(
                    queue_name(DeliveryRoute(catalog, queue_class)),
                    durable=True,
                    arguments=CHECK_QUEUE_ARGUMENTS,
                    timeout=BROKER_TIMEOUT,
                )
            yield CheckPublisher(channel)

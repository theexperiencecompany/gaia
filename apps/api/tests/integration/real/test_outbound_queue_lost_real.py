"""A bot message published to a real RabbitMQ that no longer has its queue still reaches it."""

import asyncio

import aio_pika
import pytest

from app.config.settings import settings
from app.constants.outbound import OUTBOUND_QUEUES
from app.db.rabbitmq import RabbitMQPublisher
from tests.helpers import present, worker_rabbitmq_url

QUEUE = "outbound.imessage"
# Ample for a few round trips; a lost queue fails here instead of hanging.
WAIT_SECONDS = 15


@pytest.mark.service
@pytest.mark.regression
async def test_a_reply_sent_after_the_broker_lost_its_queue_is_delivered() -> None:
    """The broker handed the message back, and it was reported as sent."""
    publisher = RabbitMQPublisher(worker_rabbitmq_url(present(settings.RABBITMQ_URL)))
    async with asyncio.timeout(WAIT_SECONDS):
        await publisher.declare_outbound_topology()
        await present(publisher.channel).queue_delete(QUEUE)

        await publisher.publish_outbound(QUEUE, b"reply")
        await publisher.close()

    # A connection of its own, so the publisher's cannot restore the queue for it.
    async with (
        asyncio.timeout(WAIT_SECONDS),
        await aio_pika.connect(publisher.amqp_url) as connection,
    ):
        queue = await (await connection.channel()).get_queue(QUEUE)
        message = present(await queue.get(timeout=WAIT_SECONDS))
        await message.ack()
        assert message.body == b"reply"


@pytest.mark.service
async def test_a_queue_with_other_settings_does_not_stop_a_lost_one_from_coming_back() -> None:
    first = next(iter(OUTBOUND_QUEUES.values()))
    assert first != QUEUE
    url = worker_rabbitmq_url(present(settings.RABBITMQ_URL))
    async with asyncio.timeout(WAIT_SECONDS), await aio_pika.connect(url) as connection:
        channel = await connection.channel()
        for queue in (first, QUEUE):
            await channel.queue_delete(queue)
        await channel.declare_queue(first, durable=True)
        try:
            publisher = RabbitMQPublisher(url)
            await publisher.publish_outbound(QUEUE, b"reply")
            await publisher.close()

            message = present(await (await channel.get_queue(QUEUE)).get(timeout=WAIT_SECONDS))
            await message.ack()
            assert message.body == b"reply"
        finally:
            await channel.queue_delete(first)

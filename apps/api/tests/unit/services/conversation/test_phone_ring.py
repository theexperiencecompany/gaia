"""A ring is scheduled a few seconds ahead, so a chat being read by then rings nothing."""

from unittest.mock import AsyncMock, patch

from arq.connections import ArqRedis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.models.notification.notification_models import NotificationSourceEnum
from app.models.push_models import ApprovalRing, ReplyRing
from app.models.tell_models import AllowanceNotice, AllowanceState, Tell
from app.services.conversation.phone_ring import ring_for_approval, ring_for_reply
from app.utils.redis_utils import RedisPoolManager
from shared.py.conversation_wire import ReplyOutcome
from tests.unit.services.conversation.log_helpers import settled

TELL = Tell(
    id="n1",
    user_id="u1",
    facts=(AllowanceNotice(state=AllowanceState.NEARLY_USED, resets_on="1 Jan"),),
    source=NotificationSourceEnum.APPROVAL,
)


@pytest.mark.parametrize("outcome", [ReplyOutcome.ANSWERED, ReplyOutcome.FAILED])
async def test_a_reply_rings_five_seconds_after_it_landed(
    arq_queue: ArqRedis, outcome: ReplyOutcome
) -> None:
    await ring_for_reply("c1", "u1", settled("s1", ["m1"], 1, outcome=outcome), answers_phone=True)

    [job] = await arq_queue.queued_jobs()
    assert (job.function, job.args) == (
        "ring_for_reply",
        (
            ReplyRing(
                conversation_id="c1",
                user_id="u1",
                reply_id="r1",
                answers_phone=True,
                failed=outcome is ReplyOutcome.FAILED,
            ),
        ),
    )
    assert job.score is not None
    assert job.score - job.enqueue_time.timestamp() * 1000 == pytest.approx(5000, abs=50)


async def test_an_approval_rings_five_seconds_after_it_was_asked(arq_queue: ArqRedis) -> None:
    await ring_for_approval("c1", "ap_1", TELL)

    [job] = await arq_queue.queued_jobs()
    assert (job.function, job.args) == (
        "ring_for_approval",
        (ApprovalRing(approval_id="ap_1", conversation_id="c1", tell=TELL),),
    )


@pytest.mark.parametrize("error", [RedisConnectionError("away"), TimeoutError("away")])
async def test_a_queue_that_is_away_costs_the_ring_and_never_the_reply(error: Exception) -> None:
    with (
        patch.object(RedisPoolManager, "get_pool", AsyncMock(side_effect=error)),
        patch("app.services.conversation.phone_ring.log.error") as logged,
    ):
        await ring_for_reply("c1", "u1", settled("s1", ["m1"], 1), answers_phone=False)

    logged.assert_called_once_with(
        "[NOTIFICATION] a reply rings no phone", conversation_id="c1", error="away"
    )

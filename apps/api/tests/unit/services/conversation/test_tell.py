"""What GAIA tells a user on its own reaches them only as the model wrote it, or not at all."""

from unittest.mock import AsyncMock

from arq import Retry
from prometheus_client import REGISTRY
import pytest

from app.constants.chat import ConversationSource
from app.constants.notifications import (
    TELL_MAX_TRIES,
    TELL_RETRY_DELAY,
    NotificationChannel,
    NotificationKind,
)
from app.models.conversation_log_models import UserMessage
from app.models.hil_models import ApprovalDetail
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.tell_models import (
    ApprovalAsk,
    AskedWhere,
    LinkPurpose,
    Tell,
    TellLink,
    WrittenTell,
)
from app.services.conversation import tell
from app.services.notification_service import notification_service
from app.workers.tasks.tell_tasks import tell_user_job
from tests.factories import stable_object_id
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = pytest.mark.unit

USER_ID = stable_object_id("tell-user")
CHAT_URL = "https://heygaia.test/c/todo-chat"
TELL = Tell(
    id="tell-1",
    user_id=USER_ID,
    conversation_id="todo-chat",
    facts=(
        ApprovalAsk(
            action="Email bob@x.com about “Q3”",
            details=(ApprovalDetail(label="Message", value="“Numbers attached”"),),
            integration="Gmail",
            answered=AskedWhere.IN_GAIA,
        ),
    ),
    links=(TellLink(purpose=LinkPurpose.ANSWER_IN_CHAT, url=CHAT_URL),),
    source=NotificationSourceEnum.APPROVAL,
    channels=(
        ChannelConfig(channel_type="push"),
        ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
    ),
    details=ApprovalNotification(
        kind=NotificationKind.APPROVAL, conversation_id="todo-chat", approval_id="ap-1"
    ),
)
WRITTEN = WrittenTell(
    title="Email to Bob waiting",
    message=f"Ready to send Bob the Q3 numbers. Okay to go? [Have a look first]({CHAT_URL})",
)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[NotificationRequest]:
    delivered: list[NotificationRequest] = []

    async def notify(request: NotificationRequest) -> None:
        delivered.append(request)

    monkeypatch.setattr(notification_service, "notify", notify)
    return delivered


def _failed_tells() -> float:
    return REGISTRY.get_sample_value("gaia_tell_total", {"outcome": "failed"}) or 0.0


async def test_the_user_reads_only_what_the_model_wrote_from_the_facts(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await conversation_runtime.log.append(
        "todo-chat",
        USER_ID,
        UserMessage(
            id="m1", text="chase Bob for the Q3 numbers", surface=ConversationSource.TELEGRAM
        ),
    )
    writer = AsyncMock(return_value=WRITTEN)
    monkeypatch.setattr(tell, "ainvoke_structured", writer)

    assert await tell_user_job({"job_try": 1}, TELL) == "sent:tell-1"

    [request] = sent
    assert (request.message, request.content.title, request.content.body) == (
        WRITTEN.message,
        WRITTEN.title,
        WRITTEN.message,
    )
    assert (request.id, request.channels, request.details) == (
        TELL.id,
        list(TELL.channels),
        TELL.details,
    )
    # The writer got the facts, the link and the chat they come from; never a template to fill.
    prompt = writer.await_args.args[1]
    assert "Email bob@x.com about “Q3”" in prompt
    assert CHAT_URL in prompt
    assert "chase Bob for the Q3 numbers" in prompt


async def test_a_message_that_drops_a_link_is_written_again_never_sent(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dropped = WrittenTell(title="Email to Bob", message="Okay to send Bob the Q3 numbers?")
    monkeypatch.setattr(tell, "ainvoke_structured", AsyncMock(return_value=dropped))

    with pytest.raises(Retry):
        await tell_user_job({"job_try": 1}, TELL)
    assert sent == []


async def test_when_the_model_stays_down_nothing_is_sent_and_the_team_is_alerted(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tell, "ainvoke_structured", AsyncMock(side_effect=TimeoutError("provider down"))
    )
    failed_before = _failed_tells()

    defers = []
    for job_try in range(1, TELL_MAX_TRIES):
        with pytest.raises(Retry) as retried:
            await tell_user_job({"job_try": job_try}, TELL)
        defers.append(retried.value.defer_score)
    # Backs off: 15 s, then doubling, a few minutes in all.
    assert defers == [
        int((TELL_RETRY_DELAY * 2**n).total_seconds() * 1000) for n in range(TELL_MAX_TRIES - 1)
    ]
    assert _failed_tells() == failed_before

    outcome = await tell_user_job({"job_try": TELL_MAX_TRIES}, TELL)

    assert outcome.startswith("failed:tell-1")
    assert sent == []
    assert _failed_tells() == failed_before + 1

"""What GAIA tells a user on its own reaches them only as the model wrote it, or not at all."""

from unittest.mock import AsyncMock, MagicMock, patch

from arq import Retry
from prometheus_client import REGISTRY
import pytest

from app.agents.llm.client import metered_config
from app.constants.chat import ConversationSource
from app.constants.conversation import RECENT_TURNS_LOOKBACK_SEQS
from app.constants.notifications import (
    TELL_MAX_TRIES,
    TELL_RETRY_DELAY,
    TELL_TASK,
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.models.conversation_log_models import UserMessage
from app.models.hil_models import ApprovalDetail
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ActionStyle,
    ChannelConfig,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.tell_models import (
    ApprovalAsk,
    AskedWhere,
    QuestionAsk,
    Tell,
    TellLink,
    WrittenTell,
)
from app.services.conversation import metrics, tell
from app.services.conversation.metrics import TellOutcome, create_tell_series
from app.services.notification_service import notification_service
from app.workers.tasks.tell_tasks import tell_user_job
from tests.factories import stable_object_id
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = pytest.mark.unit

USER_ID = stable_object_id("tell-user")
CHAT_URL = "/c/todo-chat"
LIVE_URL = "https://heygaia.test/live/s1"
APPROVAL = ApprovalAsk(
    action="Email bob@x.com about “Q3”",
    details=(ApprovalDetail(label="Message", value="“Numbers attached”"),),
    integration="Gmail",
    answered=AskedWhere.IN_GAIA,
)
QUESTION = QuestionAsk(question="Which calendar?", answered=AskedWhere.REPLY_HERE)
TELL = Tell(
    id="tell-1",
    user_id=USER_ID,
    conversation_id="todo-chat",
    facts=(APPROVAL, QUESTION),
    links=(
        TellLink(purpose=LinkPurpose.ANSWER_IN_CHAT, url=CHAT_URL),
        TellLink(purpose=LinkPurpose.LIVE_BROWSER, url=LIVE_URL),
    ),
    source=NotificationSourceEnum.APPROVAL,
    channels=(
        ChannelConfig(channel_type="push"),
        ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
    ),
    details=ApprovalNotification(
        kind=NotificationKind.APPROVAL, conversation_id="todo-chat", approval_id="ap-1"
    ),
    message_class=ProactiveMessageClass.EXPIRING,
)
WRITTEN = WrittenTell(
    title="Email to Bob waiting",
    message="Ready to send Bob the Q3 numbers. Okay to go? Also, which calendar?",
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
    # A full window of turns: the oldest one in it still reaches the writer.
    for n in range(1, RECENT_TURNS_LOOKBACK_SEQS + 1):
        await conversation_runtime.log.append(
            "todo-chat",
            USER_ID,
            UserMessage(id=f"m{n}", text=f"turn {n}", surface=ConversationSource.TELEGRAM),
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
    assert (request.id, request.channels, request.details, request.message_class) == (
        TELL.id,
        list(TELL.channels),
        TELL.details,
        ProactiveMessageClass.EXPIRING,
    )
    # The comms voice writes it, metered to the user; never a template to fill.
    schema, prompt = writer.await_args.args
    assert schema is WrittenTell
    assert writer.await_args.kwargs == {"label": TELL_TASK, "config": metered_config(USER_ID)}
    # One fact and one turn per line, the whole window from its oldest turn to the newest.
    assert f"{APPROVAL.model_dump_json()}\n{QUESTION.model_dump_json()}" in prompt
    # The links ride as buttons the delivery layer attaches; the writer only hears they exist.
    assert CHAT_URL not in prompt
    assert LIVE_URL not in prompt
    assert "Buttons under your message: Open in GAIA, Open the browser." in prompt
    assert [
        (
            action.label,
            action.style,
            action.config.redirect.url,
            action.config.redirect.open_in_new_tab,
        )
        for action in request.content.actions or []
        if action.config.redirect
    ] == [
        ("Open in GAIA", ActionStyle.PRIMARY, CHAT_URL, False),
        ("Open the browser", ActionStyle.PRIMARY, LIVE_URL, True),
    ]
    assert "user: turn 1\nuser: turn 2" in prompt
    assert prompt.endswith(f"user: turn {RECENT_TURNS_LOOKBACK_SEQS}")


async def test_when_the_model_stays_down_nothing_is_sent_and_the_team_is_alerted(
    conversation_runtime: Runtime,
    sent: list[NotificationRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        tell, "ainvoke_structured", AsyncMock(side_effect=TimeoutError("provider down"))
    )
    failed_before = _failed_tells()
    logged = MagicMock()
    monkeypatch.setattr(tell, "log", logged)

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
    assert logged.error.call_args.kwargs["error_type"] == "TimeoutError"


def test_every_tell_outcome_exists_at_zero_before_the_first_one() -> None:
    """The failed-tell alert reads increase(); a series born on its first failure shows no increase."""
    with patch.object(metrics, "_TELL_TOTAL") as counter:
        create_tell_series()

    assert [c.args for c in counter.labels.call_args_list] == [(o.value,) for o in TellOutcome]

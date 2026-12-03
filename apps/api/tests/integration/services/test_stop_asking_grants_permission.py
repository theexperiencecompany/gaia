"""A user's "stop asking" turn stores a standing permission with no card, and the next such call runs.

Real gate, consent check, grant tool, permissions service and HIL preferences over the
in-memory conversation log; the user store, the tool catalog and the intent judge's model
are the seams.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import StructuredTool
import pytest
from tests.unit.services.conversation.runtime_doubles import CONVERSATION, USER, Runtime
from tests.unit.services.hil.conftest import make_request

from app.agents.tools import account_tools
from app.constants.chat import ConversationSource
from app.constants.hil import GRANT_STANDING_PERMISSION_TOOL, PermissionScope
from app.models.conversation_log_models import UserMessage, WorkStarted
from app.models.hil_models import StandingPermission
from app.services.conversation.log import accept
from app.services.conversation.runtime import install_runtime_ports
from app.services.hil import gate
from app.services.hil.intent import AutoContext, IntentDecision

STREAM = "run-1"
DRAFT_TOOL = "GMAIL_CREATE_EMAIL_DRAFT"
SAID = "you have to do this for all mails... stop asking permission for gmail drafts"
GRANT = "stop asking permission for gmail drafts"


@dataclass
class UserStore:
    """The user repository's HIL fields, held in memory."""

    permissions: list[StandingPermission] = field(default_factory=list)

    async def get(self, user_id: str) -> SimpleNamespace | None:
        held = [p.model_dump(mode="json") for p in self.permissions]
        return SimpleNamespace(hil_preferences={"standing_permissions": held})

    async def add_standing_permission(self, user_id: str, permission: StandingPermission) -> None:
        self.permissions.append(permission)


class PermissionReadingJudge:
    """The judge's model: it runs a call only when a permission the user granted reaches it."""

    async def decide(self, *, auto: AutoContext, **_call: Any) -> IntentDecision:
        if any(p.grant == GRANT for p in auto.permissions):
            return IntentDecision("accept", "covered", standing_scope=auto.permissions[0].scope)
        return IntentDecision("ask", "no permission reaches it")


@pytest.fixture
def store() -> Iterator[UserStore]:
    users = UserStore()
    ledger = MagicMock()
    ledger.recent_tool_outcomes = AsyncMock(return_value=[])
    ledger.find_live = AsyncMock(return_value=None)
    ledger.find_latest_denied = AsyncMock(return_value=None)
    ledger.find_amended = AsyncMock(return_value=None)
    ledger.register = AsyncMock(return_value="ap_abc1234567")
    registry = MagicMock()
    registry.get_category = MagicMock(return_value=None)
    with (
        patch("app.services.hil.preferences.user_repository", new=users),
        patch("app.services.hil.standing_permissions.user_repository", new=users),
        patch(
            "app.services.hil.standing_permissions.get_integration_tool_list",
            new=AsyncMock(return_value=[DRAFT_TOOL]),
        ),
        patch("app.services.hil.policy.is_tool_destructive", new=AsyncMock(return_value=True)),
        patch("app.services.hil.gate.approval_ledger_repository", new=ledger),
        patch("app.services.hil.gate.get_tool_registry", new=AsyncMock(return_value=registry)),
        patch("app.services.hil.gate.get_all_instructions", new=AsyncMock(return_value={})),
        patch("app.services.hil.gate.get_account_record", new=AsyncMock(return_value=None)),
        patch("app.services.hil.gate.record_approval_requested", new=AsyncMock()),
        patch("app.services.hil.gate.announce_approval", new=AsyncMock()),
        patch("app.services.hil.gate.new_approval_id", return_value="ap_abc1234567"),
        patch("app.services.hil.gate.JevIntentJudge", new=PermissionReadingJudge),
    ):
        yield users


@pytest.mark.regression
async def test_stop_asking_saves_a_permission_and_the_next_draft_runs_with_no_card(
    store: UserStore,
) -> None:
    """Regression for conversation 4def02d6: four "stop asking" turns each raised another card."""
    runtime = Runtime()
    install_runtime_ports(runtime.ports)
    said = UserMessage(id="u1", text=SAID, surface=ConversationSource.WHATSAPP)
    await accept(runtime.ports, CONVERSATION, USER, said)
    work = WorkStarted(
        id=f"work:{STREAM}", task_id=STREAM, cause_through=1, answers=("u1",), detached=True
    )
    await accept(runtime.ports, CONVERSATION, USER, work)
    run = {
        "stream_id": STREAM,
        "user_id": USER,
        "conversation_id": CONVERSATION,
        "user_messages": [SAID],
    }

    grant_args = {"grant": GRANT, "integration": "gmail"}
    grant = make_request(name=GRANT_STANDING_PERMISSION_TOOL, args=grant_args, configurable=run)
    assert await gate.decide_tool_call(grant) is None
    await account_tools.grant_standing_permission.ainvoke(grant_args, config={"configurable": run})

    (saved,) = store.permissions
    assert (saved.scope, saved.integration, saved.grant) == (PermissionScope.APP, "gmail", GRANT)

    draft_tool = StructuredTool.from_function(
        func=lambda to: None, name=DRAFT_TOOL, description="Create a Gmail draft."
    )
    draft = make_request(
        name=DRAFT_TOOL, args={"to": "ravi@on-track.in"}, tool=draft_tool, configurable=run
    )
    assert await gate.decide_tool_call(draft) is None

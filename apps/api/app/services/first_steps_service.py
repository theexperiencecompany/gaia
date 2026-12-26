"""The activation checklist.

Every done is derived from a real signal at read time — there is no way to
mark a step done, so nothing a browser sends can fake progress. Only the
collapse is persisted, on the user document.
"""

import asyncio

from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflows import workflow_repository
from app.models.first_steps_models import (
    FirstStep,
    FirstStepKey,
    FirstStepsResponse,
    PhoneFirstStep,
    PhoneFirstStepKey,
    PhoneFirstStepsResponse,
)
from app.models.integration_models import UserIntegrationDocument
from app.models.user_models import UserDocument
from app.services.analytics_service import capture
from app.services.integrations.integration_status import get_all_integrations_status
from app.services.platform_link_service import linked_platforms_of
from app.services.system_workflows.registry import UNLISTED_KEYS
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.onboarding import FirstStepsCollapsed


async def get_first_steps(user_id: str) -> FirstStepsResponse:
    """Return the checklist with each step's done derived from live data."""
    user = await user_repository.get(user_id)
    if user is None:
        raise _user_not_found(user_id)
    return await _build_checklist(user)


async def set_first_steps_collapsed(user_id: str, collapsed: bool) -> FirstStepsResponse:
    """Collapse or expand the checklist; idempotent. Returns it as it stands."""
    if not await user_repository.set_first_steps_collapsed(user_id, collapsed):
        raise _user_not_found(user_id)
    checklist = await get_first_steps(user_id)
    capture(
        UserId(user_id),
        FirstStepsCollapsed(
            collapsed=collapsed,
            steps_done=sum(step.done for step in checklist.steps),
            steps_total=len(FirstStepKey),
        ),
    )
    return checklist


async def _build_checklist(user: UserDocument) -> FirstStepsResponse:
    sent_message, integration_status, created = await asyncio.gather(
        conversation_repository.has_sent_message(user.id),
        # The canonical connected-set reader: it covers Composio accounts that
        # predate a ``user_integrations`` row, which a raw table count would miss.
        get_all_integrations_status(user.id),
        # Auto-provisioned system workflows and todo-backed ones are not the
        # user authoring a workflow.
        workflow_repository.count_for_user(
            user.id,
            unlisted_keys=UNLISTED_KEYS,
            exclude_todo_workflows=True,
            exclude_system_workflows=True,
        ),
    )
    return FirstStepsResponse(
        steps=[
            FirstStep(key=FirstStepKey.SAY_HI, done=sent_message),
            FirstStep(key=FirstStepKey.CONNECT_INTEGRATION, done=any(integration_status.values())),
            FirstStep(key=FirstStepKey.LINK_PLATFORM, done=bool(linked_platforms_of(user))),
            FirstStep(key=FirstStepKey.CREATE_WORKFLOW, done=created > 0),
        ],
        collapsed=_is_collapsed(user),
    )


async def get_phone_first_steps(user_id: str) -> PhoneFirstStepsResponse:
    """Return the user's four steps, each done derived from live data."""
    user = await user_repository.get(user_id)
    if user is None:
        raise _user_not_found(user_id)
    sent_message, connected, gmail, briefing = await asyncio.gather(
        conversation_repository.has_sent_message(user_id),
        get_all_integrations_status(user_id),
        user_integration_repository.get_for_user(user_id, GMAIL_INTEGRATION_ID),
        briefing_state_repository.state_for(user_id),
    )
    has_gmail = connected.get(GMAIL_INTEGRATION_ID, False)
    done = {
        PhoneFirstStepKey.SET_UP_GAIA: True,
        PhoneFirstStepKey.CONNECT_GMAIL: has_gmail,
        PhoneFirstStepKey.HAND_OVER_JOB: sent_message,
        PhoneFirstStepKey.CONNECT_CALENDAR: connected.get(GOOGLE_CALENDAR_INTEGRATION_ID, False),
        PhoneFirstStepKey.PICK_BRIEF_TIME: briefing.has_chosen_schedule,
    }
    left_out = (
        PhoneFirstStepKey.CONNECT_CALENDAR
        if not has_gmail or _connected_after_setup(user, gmail)
        else PhoneFirstStepKey.CONNECT_GMAIL
    )
    return PhoneFirstStepsResponse(
        steps=[PhoneFirstStep(key=key, done=done[key]) for key in done if key is not left_out],
        collapsed=_is_collapsed(user),
    )


def _is_collapsed(user: UserDocument) -> bool:
    return user.first_steps is not None and user.first_steps.collapsed


def _connected_after_setup(user: UserDocument, gmail: UserIntegrationDocument | None) -> bool:
    """Whether Gmail was a step they did later: it stays on their list, done, instead of vanishing."""
    set_up_at = user.onboarding.completed_at if user.onboarding else None
    connected_at = gmail.connected_at if gmail else None
    return set_up_at is not None and connected_at is not None and connected_at > set_up_at


def _user_not_found(user_id: str) -> AppError:
    return AppError(
        message="User not found",
        why="no user document matches the authenticated session's id",
        status_code=404,
        meta={"user_id": user_id},
    )

"""Support LangChain tools for creating and managing support tickets."""

from typing import Annotated

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import ValidationError

from app.constants.chat import ConversationSource, SourceCategory
from app.constants.log_tags import LogTag
from app.decorators import with_doc
from app.models.agent_config import read_agent_configurable
from app.models.agent_models import current_stream_writer, get_user_id
from app.models.support_models import SupportRequestCreate, SupportRequestType, SupportTicketDraft
from app.models.tool_card_registry import tool_card
from app.services import user_service
from app.services.support_service import SupportLimitReachedError, submit_from_chat
from app.templates.docstrings.support_tool_docs import (
    CREATE_SUPPORT_TICKET,
    NO_CARD_HERE,
    SEND_SUPPORT_REQUEST,
)
from shared.py.wide_events import log


@tool
@with_doc(CREATE_SUPPORT_TICKET)
async def create_support_ticket(
    config: RunnableConfig,
    ticket_type: Annotated[
        SupportRequestType,
        "Type of support request: 'support' for technical issues/help, 'feature' for enhancement requests",
    ],
    title: Annotated[str, "Brief, descriptive title of the issue or request (1-200 characters)"],
    description: Annotated[
        str,
        "Detailed explanation of the issue, steps to reproduce, or feature details (10-5000 characters)",
    ],
) -> str:
    """
    Create a support ticket draft for the user to review and submit.

    This tool prepares support ticket data and streams it to the frontend for user review.
    The user can edit the details and submit when ready.

    Args:
        config: Runtime configuration containing user metadata
        ticket_type: Type of support request ("support" or "feature")
        title: Brief title of the issue or request
        description: Detailed description of the issue or request

    Returns:
        String confirmation that the support ticket draft has been prepared
    """
    if not _shows_a_card(config):
        return NO_CARD_HERE
    user_id = get_user_id(config)
    try:
        log.set(tool={"name": "create_support_ticket", "action": "create"})
        log.info(f"{LogTag.TOOL} Preparing support ticket draft")

        user = await user_service.get_user_by_id(user_id)

        if not user:
            return "Error: user not found. Please ensure you are logged in."

        user_email = user.email
        user_name = user.name if user.name is not None else "User"

        request_type = SupportRequestType(ticket_type.lower())

        draft = SupportTicketDraft(
            type=request_type,
            title=title.strip(),
            description=description.strip(),
            user_name=user_name,
            user_email=user_email,
        )

        writer = current_stream_writer()
        writer({"progress": "Creating support ticket..."})
        writer(tool_card("support_ticket_data", [draft]))

        log.info(f"{LogTag.TOOL} Support ticket draft prepared", user_id=user_id)

        # Return confirmation message
        ticket_type_display = (
            "feature request" if request_type == SupportRequestType.FEATURE else "support ticket"
        )
        return (
            f"Drafted a {ticket_type_display} for you. Check it over and hit "
            "Submit Ticket when it looks right."
        )

    except Exception as e:
        log.error(f"{LogTag.TOOL} Error preparing support ticket", error_type=e.__class__.__name__)
        return f"Error: could not prepare your support ticket: {e!s}"


@tool
@with_doc(SEND_SUPPORT_REQUEST)
async def send_support_request(
    config: RunnableConfig,
    ticket_type: Annotated[SupportRequestType, "support for a problem, feature for a wish"],
    title: Annotated[str, "What it is about, in one line (1-200 characters)"],
    description: Annotated[
        str, "Everything the team needs to act, in plain text (10-5000 characters)"
    ],
) -> str:
    user = await user_service.get_user_by_id(get_user_id(config))
    if user is None:
        return "Error: user not found. Please ensure you are logged in."
    log.set(tool={"name": "send_support_request"})
    try:
        request = SupportRequestCreate(
            type=ticket_type, title=title.strip(), description=description.strip()
        )
        sent = await submit_from_chat(user, request)
    except (ValidationError, SupportLimitReachedError) as error:
        return f"Error: {error}"
    return (
        f"Sent to GAIA's team as {sent.ticket_id}. They were emailed a copy at {user.email}, and the "
        "team answers there."
    )


def _shows_a_card(config: RunnableConfig) -> bool:
    """Whether the chat is one of GAIA's own apps, where the draft's Submit button is."""
    source = ConversationSource.coerce(read_agent_configurable(config).conversation_source)
    return source is None or SourceCategory.from_source(source) is SourceCategory.UI


tools = [create_support_ticket, send_support_request]

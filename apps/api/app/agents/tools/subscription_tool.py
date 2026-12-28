"""Subscription tools — read the user's billing state, explain a charge, hand over an invoice or a link.

Each reads the live billing system rather than the agent's context, because
plan and price are the two facts GAIA must never guess about: telling a paying
customer they have no plan, or quoting a price that moved, is the kind of wrong
answer people screenshot. None of them moves money: cancelling and refunds are the user's own to do.
"""

from typing import Annotated

from fastapi import HTTPException
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.agents.tools.coding._context import get_session_id
from app.agents.workspace.paths import session_download_relpath
from app.config.settings import settings
from app.constants.apple_purchases import APPLE_SUBSCRIPTIONS_URL
from app.constants.chat import ConversationSource
from app.constants.log_tags import LogTag
from app.constants.payments import (
    NO_PLANS_HERE_MESSAGE,
    NO_USER_MESSAGE,
    NOT_IN_A_GROUP,
    PHONE_PURCHASE_RULE,
)
from app.decorators import with_doc
from app.models.agent_models import AgentConfigurable, agent_configurable, get_user_id
from app.models.payment_models import PlanDuration, Seller, SubscriptionDetails
from app.services.conversation.bot_followers import followed_session
from app.services.payments.apple.products import is_sold_through_apple
from app.services.payments.payment_service import payment_service
from app.services.storage import write_session_file
from app.templates.docstrings.subscription_tool_docs import (
    CREATE_UPGRADE_LINK,
    GET_BILLING_LINK,
    GET_PAYMENT_DETAILS,
    GET_SUBSCRIPTION_DETAILS,
    SAVE_INVOICE,
)
from app.utils.money import format_money
from shared.py.wide_events import log


def _in_phone_app(configurable: AgentConfigurable) -> bool:
    source = ConversationSource.coerce(configurable.get("conversation_source"))
    return source is ConversationSource.MOBILE


def _format_details(details: SubscriptionDetails, *, in_phone_app: bool) -> str:
    if not details.is_subscribed:
        return "Plan: none\nSubscribed: no. There is no free plan: GAIA needs Pro to chat or start new work."

    lines = [
        f"Plan: {details.plan_name or details.plan_type.value.capitalize()}",
        f"Subscribed: yes (status: {details.status.value if details.status else 'unknown'})",
    ]
    if details.seller is Seller.APPLE:
        lines.append(
            "Sold by: Apple. Only Apple can change, cancel or refund it, or show its invoices: "
            f"{APPLE_SUBSCRIPTIONS_URL}"
        )
    elif in_phone_app:
        lines.append("Bought on the web, and changed or cancelled there.")
    shows_money = details.seller is Seller.APPLE or not in_phone_app
    if shows_money and details.amount is not None and details.currency:
        cycle = (
            f" per {details.billing_cycle.value.removesuffix('ly')}"
            if details.billing_cycle
            else ""
        )
        lines.append(f"Price: {format_money(details.amount, details.currency)}{cycle}")
    if details.next_billing_date:
        renews = "Cancels on" if details.cancel_at_next_billing_date else "Renews on"
        lines.append(f"{renews}: {details.next_billing_date:%Y-%m-%d}")
    if details.cancel_at_next_billing_date:
        lines.append(
            "Cancellation is scheduled: Pro access continues until the date above, "
            "then GAIA stops until they subscribe again."
        )

    if not shows_money:
        lines.append(PHONE_PURCHASE_RULE)
    elif details.payments:
        lines.append(f"Recent charges ({len(details.payments)}):")
        lines.extend(
            f"  - {payment.created_at.date()} "
            f"{format_money(payment.amount, payment.currency)} "
            f"({payment.status or 'unknown'}) id={payment.payment_id}"
            for payment in details.payments
        )
    elif details.seller is not Seller.APPLE:
        lines.append("Recent charges: none recorded yet.")

    return "\n".join(lines)


@tool
@with_doc(GET_SUBSCRIPTION_DETAILS)
async def get_subscription_details(config: RunnableConfig) -> str:
    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    if not user_id:
        return NO_USER_MESSAGE
    if not settings.deployment.enforces_plans:
        return NO_PLANS_HERE_MESSAGE

    details = await payment_service.get_subscription_details(user_id)
    log.set(
        tool={"name": "get_subscription_details"},
        payment={
            "operation": "agent_status_read",
            "plan_type": details.plan_type.value,
            "payment_count": len(details.payments),
        },
    )
    return _format_details(details, in_phone_app=_in_phone_app(configurable))


@tool
@with_doc(CREATE_UPGRADE_LINK)
async def create_upgrade_link(
    config: RunnableConfig,
    billing_cycle: Annotated[
        PlanDuration, "Billing cycle for the subscription: monthly (default) or yearly"
    ] = PlanDuration.MONTHLY,
) -> str:
    configurable: AgentConfigurable = agent_configurable(config)
    user_id = configurable.get("user_id")
    if not user_id:
        return NO_USER_MESSAGE
    if not settings.deployment.enforces_plans:
        return NO_PLANS_HERE_MESSAGE

    log.set(tool={"name": "create_upgrade_link"})

    status = await payment_service.get_user_subscription_status(user_id)
    if status.is_subscribed:
        return (
            "This user is already on GAIA Pro, no checkout needed. "
            "Tell them that instead of sending a payment link."
        )

    if _in_phone_app(configurable):
        how = (
            "Tell them to open Settings, then Plan, to get GAIA Pro."
            if is_sold_through_apple()
            else "GAIA Pro can't be bought inside the phone app yet."
        )
        return f"{how} {PHONE_PURCHASE_RULE}"

    pro = await payment_service.create_pro_checkout(user_id, billing_cycle)
    checkout = pro.checkout
    if not checkout.payment_link:
        raise RuntimeError("Dodo returned a checkout session without a payment link")

    # Issued, not attempted: the event only fires once a link actually exists.
    log.set(payment={"operation": "agent_upgrade_link", "billing_cycle": billing_cycle})
    log.audit(
        "upgrade checkout link issued",
        actor=user_id,
        payment={"operation": "agent_upgrade_link"},
    )
    log.info(f"{LogTag.TOOL} Upgrade link created", billing_cycle=billing_cycle)

    period = billing_cycle.value.removesuffix("ly")
    lines = [f"GAIA Pro: {format_money(pro.plan.amount, pro.plan.currency)} per {period}."]
    if pro.plan.features:
        # Straight from the plan catalogue, so the pitch can never promise
        # something the plan stopped including.
        lines.append("Includes: " + "; ".join(pro.plan.features))
    lines.append(f"Checkout link (already tied to this user's account): {checkout.payment_link}")
    lines.append("Give them the link as-is. It stays valid for about an hour.")
    return "\n".join(lines)


def _no_web_billing_here(configurable: AgentConfigurable) -> str | None:
    """Return what to say where the user's web billing cannot be read, or None where it can."""
    if not configurable.get("user_id"):
        return NO_USER_MESSAGE
    if not settings.deployment.enforces_plans:
        return NO_PLANS_HERE_MESSAGE
    return PHONE_PURCHASE_RULE if _in_phone_app(configurable) else None


async def _not_private(config: RunnableConfig) -> str | None:
    """Return what to say when others read this chat, where nothing that opens the user's billing belongs."""
    session_id = get_session_id(config)
    session = await followed_session(session_id) if session_id else None
    return NOT_IN_A_GROUP if session is not None and session.in_group else None


@tool
@with_doc(GET_PAYMENT_DETAILS)
async def get_payment_details(
    config: RunnableConfig,
    payment_id: Annotated[str, "The charge's id, from get_subscription_details"],
) -> str:
    instead = _no_web_billing_here(agent_configurable(config))
    if instead is not None:
        return instead
    user_id = get_user_id(config)
    log.set(tool={"name": "get_payment_details"}, payment={"operation": "agent_payment_read"})
    try:
        payment = await payment_service.get_payment(user_id, payment_id)
    except HTTPException as error:
        return f"Error: {error.detail}"
    lines = [
        f"{format_money(payment.amount, payment.currency)} on {payment.created_at.date()}: "
        f"{payment.status or 'unknown'}"
    ]
    if payment.card_last_four:
        lines.append(f"Card ending {payment.card_last_four}")
    if payment.error_code or payment.error_message:
        said = ": ".join(part for part in (payment.error_code, payment.error_message) if part)
        lines.append(f"The bank said: {said}")
    lines += [
        f"Refund of {format_money(refund.amount, payment.currency) if refund.amount else 'unknown'} "
        f"on {refund.created_at.date()}: {refund.status}"
        for refund in payment.refunds
    ]
    return "\n".join(lines)


@tool
@with_doc(SAVE_INVOICE)
async def save_invoice(
    config: RunnableConfig,
    payment_id: Annotated[str, "The charge's id, from get_subscription_details"],
) -> str:
    instead = _no_web_billing_here(agent_configurable(config)) or await _not_private(config)
    if instead is not None:
        return instead
    user_id = get_user_id(config)
    session_id = get_session_id(config)
    if not session_id:
        return "Error: an invoice is saved into a chat's files, and this run has no chat"
    try:
        pdf = await payment_service.get_invoice_pdf_bytes(user_id, payment_id)
    except HTTPException as error:
        return f"Error: {error.detail}"
    _, path = await write_session_file(
        user_id=user_id,
        conversation_id=session_id,
        relative_path=session_download_relpath(f"gaia-invoice-{payment_id}.pdf"),
        content=pdf,
    )
    log.audit("invoice sent to its owner", actor=user_id, payment={"payment_id": payment_id})
    return f"Saved: {path}. Attach this path to the reply so they get the file."


@tool
@with_doc(GET_BILLING_LINK)
async def get_billing_link(config: RunnableConfig) -> str:
    instead = _no_web_billing_here(agent_configurable(config)) or await _not_private(config)
    if instead is not None:
        return instead
    user_id = get_user_id(config)
    try:
        link = await payment_service.get_customer_portal_url(user_id)
    except HTTPException as error:
        return f"Error: {error.detail}"
    log.audit("billing portal opened", actor=user_id, provider="dodo")
    return (
        f"{link.url}\nTheir own billing page: past invoices, the card on file, cancelling and "
        "starting again. It signs them in, so give it to nobody else, and it stops working soon."
    )


tools = [
    get_subscription_details,
    create_upgrade_link,
    get_payment_details,
    save_invoice,
    get_billing_link,
]

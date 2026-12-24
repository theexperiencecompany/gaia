"""Ready-made people to sign a phone in as, each in one state the app has to handle.

Their plans are bought from the pretend App Store and recorded by the real billing code, so a
person's state is one a real customer can be in.
"""

from enum import StrEnum
from typing import Final

from app.db.repositories.subscriptions import subscription_repository
from app.db.repositories.users import user_repository
from app.models.payment_models import PlanDuration, Seller
from app.models.user_models import UserDocument
from app.schemas.dev_schemas import PretendPurchase, SeedDevDataRequest
from app.services.dev_service import delete_dev_user, mint_dev_user, seed_dev_data
from app.services.dev_store_service import ended_notice, owned_purchases, sell
from app.services.payments.apple.account_token import account_token
from app.services.payments.apple.products import APPLE_PRODUCT_IDS
from app.services.payments.apple.purchases import process_notification, record_purchase


class Persona(StrEnum):
    """Whom a phone can be signed in as."""

    NEW = "new"
    PAYING = "paying"
    ENDED = "ended"
    PAID_ELSEWHERE = "paid_elsewhere"


# Resend's own test inbox: dev shares production's email account, where a made-up domain bounces.
_EMAIL: Final = "delivered+phone-{}@resend.dev"
_NAMES: Final = {
    Persona.NEW: "Nina New",
    Persona.PAYING: "Priya Paying",
    Persona.ENDED: "Eddie Ended",
    Persona.PAID_ELSEWHERE: "Owen Elsewhere",
}
#: Whose Pro the store account on PAID_ELSEWHERE's phone pays for.
_HOLDER_EMAIL: Final = _EMAIL.format("holder")
_SAMPLE_CHATS: Final = 3


def persona_email(persona: Persona) -> str:
    """Return the account a persona signs in to."""
    return _EMAIL.format(persona.value.replace("_", "-"))


async def _buy_pro(user_id: str) -> str:
    """Buy the monthly plan and have it recorded; return the subscription's id with the store."""
    purchase = await sell(APPLE_PRODUCT_IDS[PlanDuration.MONTHLY], account_token(user_id))
    await record_purchase(user_id, purchase.signed)
    bought = await subscription_repository.get_active_for_user(user_id, seller=Seller.APPLE)
    if bought is None:
        raise RuntimeError("the pretend store's purchase was recorded without turning Pro on")
    return bought.seller_id


async def _make_ready(persona: Persona, email: str) -> UserDocument:
    """Create the person and bring them to their state."""
    user = await mint_dev_user(email, _NAMES[persona])
    if persona is Persona.NEW:
        return user
    await seed_dev_data(SeedDevDataRequest(email=email, conversations=_SAMPLE_CHATS))
    if persona is Persona.PAID_ELSEWHERE:
        holder = await mint_dev_user(_HOLDER_EMAIL, "Hana Holder")
        if not await owned_purchases(holder.id):
            await _buy_pro(holder.id)
        return user
    subscription_id = await _buy_pro(user.id)
    if persona is Persona.ENDED:
        await process_notification(ended_notice(subscription_id, user.id))
    return user


async def prepare_persona(persona: Persona, *, start_over: bool) -> UserDocument:
    """Return the person as they were left, made ready when they do not exist or start over."""
    email = persona_email(persona)
    if start_over and await user_repository.get_by_email(email):
        await delete_dev_user(email)
    return await user_repository.get_by_email(email) or await _make_ready(persona, email)


async def store_account_of(user: UserDocument) -> list[PretendPurchase]:
    """Return what the store account on this person's phone pays for, possibly for someone else."""
    holder = None
    if user.email == persona_email(Persona.PAID_ELSEWHERE):
        holder = await user_repository.get_by_email(_HOLDER_EMAIL)
    return await owned_purchases(holder.id if holder else user.id)

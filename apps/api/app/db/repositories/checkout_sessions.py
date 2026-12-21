"""Repository for the checkout_sessions table.

Records the Dodo checkout session id at checkout-creation time so the result page can resolve
what a user bought even when the subscription.active webhook has not landed yet (the
webhook-vs-redirect race): the session id is the stable reference Dodo can answer for before a
subscription row exists.
"""

from app.db.repositories.postgres_base import DESCENDING, UserScopedPostgresRepository
from app.db.tables.billing import CheckoutSessionRow
from app.models.payment_models import CheckoutSessionDocument


class CheckoutSessionsRepository(
    UserScopedPostgresRepository[CheckoutSessionDocument, CheckoutSessionDocument]
):
    table = CheckoutSessionRow
    document_model = CheckoutSessionDocument
    update_model = CheckoutSessionDocument
    uses_object_id = True

    async def list_recent_for_user(
        self, user_id: str, *, limit: int
    ) -> list[CheckoutSessionDocument]:
        """Return this user's most recently minted sessions, newest first.

        Deliberately not a "latest" read: every paywall block mints a session, so the newest
        row is usually unpaid and the paid one the caller wants sits below it.
        """
        return await self._find(
            CheckoutSessionRow.user_id == user_id,
            sort=[("created_at", DESCENDING)],
            limit=limit,
        )


checkout_session_repository = CheckoutSessionsRepository()

"""Repository for the mail_senders table: who writes to a user often, keyed by (user_id, address)."""

from collections.abc import Iterable, Mapping
from datetime import date

from sqlalchemy import Integer, case, cast
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.task_work import DESK_SENDER_MIN_MAILS
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.briefings import MailSenderRow
from app.db.unit_of_work import unit_of_work
from app.models.inbox_desk_models import MailSender, MailSenderUpdate, SenderNote


class MailSendersRepository(UserScopedPostgresRepository[MailSender, MailSenderUpdate]):
    table = MailSenderRow
    document_model = MailSender
    update_model = MailSenderUpdate
    uses_object_id = False
    identity_field = "address"

    async def of_user(self, user_id: str) -> dict[str, MailSender]:
        """Return every sender remembered for a user, by address."""
        found = await self._find(MailSenderRow.user_id == user_id)
        return {sender.address: sender for sender in found}

    async def count_day(
        self, user_id: str, counts: Mapping[str, int], known: Iterable[str], today: date
    ) -> None:
        """Add a morning's messages; a new address is remembered once it wrote often enough in one."""
        worth = set(known)
        rows = [
            {
                "user_id": user_id,
                "address": address,
                "first_seen": today,
                "last_seen": today,
                "days": 1,
                "mails": n,
            }
            for address, n in sorted(counts.items())
            if address and (n >= DESK_SENDER_MIN_MAILS or address in worth)
        ]
        if not rows:
            return
        counted = pg_insert(MailSenderRow).values(rows)
        is_new_day = case((MailSenderRow.last_seen < counted.excluded.last_seen, 1), else_=0)
        await self._execute(
            counted.on_conflict_do_update(
                index_elements=[MailSenderRow.user_id, MailSenderRow.address],
                set_={
                    "last_seen": counted.excluded.last_seen,
                    "days": MailSenderRow.days + cast(is_new_day, Integer),
                    "mails": MailSenderRow.mails + counted.excluded.mails,
                },
            )
        )

    @unit_of_work
    async def conclude(self, user_id: str, notes: Iterable[SenderNote]) -> None:
        """Keep what the desk concluded about senders it remembers."""
        for note in notes:
            await self._update_one(
                MailSenderUpdate(treatment=note.treatment),
                MailSenderRow.user_id == user_id,
                MailSenderRow.address == note.address,
            )

    async def note_suggested(self, user_id: str, address: str, today: date) -> None:
        """Remember a change was offered for a sender, so it is never offered again."""
        await self._update_one(
            MailSenderUpdate(suggested_on=today),
            MailSenderRow.user_id == user_id,
            MailSenderRow.address == address,
        )


mail_sender_repository = MailSendersRepository()

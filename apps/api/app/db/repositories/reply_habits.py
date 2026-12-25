"""Repository for the reply_habits table: how a user takes each kind of reply, keyed by (user_id, kind)."""

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.mail_groups import ReplyKind
from app.db.repositories.postgres_base import UserScopedPostgresRepository
from app.db.tables.mail import ReplyHabitRow
from app.models.sorted_mail_models import ReplyHabit, ReplyHabitUpdate


class ReplyHabitRepository(UserScopedPostgresRepository[ReplyHabit, ReplyHabitUpdate]):
    table = ReplyHabitRow
    document_model = ReplyHabit
    update_model = ReplyHabitUpdate
    uses_object_id = False
    identity_field = "kind"

    async def of_user(self, user_id: str) -> list[ReplyHabit]:
        """Return every kind of reply the user has sent or decided about."""
        return await self._find(ReplyHabitRow.user_id == user_id)

    async def count_sent(
        self, user_id: str, kind: ReplyKind, *, is_reworded: bool, by_itself: bool
    ) -> None:
        """Count a reply that went out: a word changed starts the row of yeses over."""
        added = 0 if by_itself or is_reworded else 1
        counted = pg_insert(ReplyHabitRow).values(
            user_id=user_id, kind=kind.value, streak=added, auto_sent=int(by_itself)
        )
        await self._execute(
            counted.on_conflict_do_update(
                index_elements=[ReplyHabitRow.user_id, ReplyHabitRow.kind],
                set_={
                    "streak": 0 if is_reworded else ReplyHabitRow.streak + added,
                    "auto_sent": ReplyHabitRow.auto_sent + int(by_itself),
                },
            )
        )

    async def decide(self, user_id: str, kind: ReplyKind, decided: ReplyHabitUpdate) -> None:
        """Keep whether GAIA sends a kind of reply by itself."""
        fields = self._dump(decided)
        await self._execute(
            pg_insert(ReplyHabitRow)
            .values(user_id=user_id, kind=kind.value, **fields)
            .on_conflict_do_update(
                index_elements=[ReplyHabitRow.user_id, ReplyHabitRow.kind], set_=fields
            )
        )


reply_habit_repository = ReplyHabitRepository()

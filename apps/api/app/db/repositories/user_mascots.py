"""Repository for the user_mascots table: one row per user who has met their own GAIA, keyed by user_id."""

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.repositories.postgres_base import PostgresRepository
from app.db.tables.identity import UserMascotRow
from app.models.mascot_models import Mascot, MascotDocument


class UserMascotRepository(PostgresRepository[MascotDocument, Mascot]):
    """The name and look each user gave their GAIA."""

    table = UserMascotRow
    document_model = MascotDocument
    update_model = Mascot
    uses_object_id = True
    identity_field = "user_id"

    async def save(self, user_id: str, mascot: Mascot) -> None:
        """Store the user's GAIA whole, so an accessory taken off is cleared."""
        look = {
            "name": mascot.name,
            "skin": mascot.skin,
            "eye_style": mascot.eye_style,
            "eye_colour": mascot.eye_colour,
            "headwear": mascot.headwear,
            "eyewear": mascot.eyewear,
            "earwear": mascot.earwear,
            "neckwear": mascot.neckwear,
            "companion": mascot.companion,
            "gag": mascot.gag,
        }
        await self._rowcount(
            pg_insert(UserMascotRow)
            .values(user_id=user_id, **look)
            .on_conflict_do_update(index_elements=[UserMascotRow.user_id], set_=look)
        )


user_mascot_repository = UserMascotRepository()

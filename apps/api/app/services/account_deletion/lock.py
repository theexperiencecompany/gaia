"""Whether an account is locked, asked by every entry point that would act for its owner."""

from app.db.repositories.users import user_repository


async def is_being_deleted(user_id: str) -> bool:
    """Whether the account waits to be erased: nothing may run or be sent for it."""
    user = await user_repository.get(user_id)
    return user is not None and user.deletion is not None

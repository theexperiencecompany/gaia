"""Pure instance-admin gate check (free of OAuth/request dependency imports)."""

from typing import TypeVar

from fastapi import HTTPException

from app.constants.auth import InstanceRole

_NOT_INSTANCE_ADMIN = "not_instance_admin"

_UserT = TypeVar("_UserT")


def assert_instance_admin(user: _UserT, *, local_auth: bool, role: InstanceRole | None) -> _UserT:
    """403 unless the caller is a local-auth account holding the admin role."""
    if not local_auth or role is not InstanceRole.ADMIN:
        raise HTTPException(status_code=403, detail=_NOT_INSTANCE_ADMIN)
    return user

"""Instance-admin authorization for the setup and members surfaces.

Administering a self-host instance means holding the admin role, which the
first account to sign up receives. The routes are only mounted for local auth;
the local-auth check here is a fail-closed second layer so a wiring mistake
surfaces as 403 instead of exposing instance management.
"""

from typing import Annotated

from fastapi import Depends

from app.api.v1.dependencies.instance_admin_policy import assert_instance_admin
from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.config.settings import settings
from app.models.user_models import AuthenticatedUser


async def require_instance_admin(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> AuthenticatedUser:
    """403 unless the caller is a local-auth account holding the admin role."""
    return assert_instance_admin(user, local_auth=settings.deployment.local_auth, role=user.role)

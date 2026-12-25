from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.models.moment_models import MomentResponse
from app.models.user_models import AuthenticatedUser
from app.services.moment_service import current_moment
from shared.py.wide_events import log

router = APIRouter(prefix="/user/moment", tags=["Moment"])


@router.get("")
async def read_moment(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> MomentResponse:
    """What is going on for the user right now, for the greeting of a new chat."""
    log.set(user={"id": user.user_id}, moment={"operation": "read"})
    moment = await current_moment(user.user_id, user.timezone)
    log.set_ns("moment", kind=moment.kind if moment else None)
    return MomentResponse(moment=moment)

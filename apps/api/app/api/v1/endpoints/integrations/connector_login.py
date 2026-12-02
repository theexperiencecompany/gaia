"""A connector's CLI sign-in, run by GAIA for the user: start it, poll it, type back a code, cancel it."""

from fastapi import APIRouter, Depends, HTTPException

from app.api.v1.dependencies.oauth_dependencies import get_user_id
from app.models.connector_login import CliLoginCodeRequest, CliLoginState
from app.services.connectors.cli_login import (
    start_login,
)
from app.services.connectors.cli_login_state import (
    LoginUnavailableError,
    cancel_login,
    login_status,
    submit_code,
)
from app.services.connectors.service import ConnectorNotFoundError
from shared.py.wide_events import log

router = APIRouter()


@router.post("/{integration_id}/cli-login", response_model=CliLoginState)
async def start_connector_login(
    integration_id: str, user_id: str = Depends(get_user_id)
) -> CliLoginState:
    log.set(user={"id": user_id}, integration={"id": integration_id, "action": "cli_login_start"})
    try:
        state = await start_login(user_id, integration_id)
    except ConnectorNotFoundError as error:
        raise HTTPException(status_code=404, detail=f"No connector {integration_id}") from error
    except LoginUnavailableError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    log.set(outcome="success", login={"phase": state.phase, "session": state.session_id})
    log.audit(
        "connector cli login started",
        actor=user_id,
        resource=integration_id,
        session=state.session_id,
    )
    return state


@router.get("/{integration_id}/cli-login", response_model=CliLoginState | None)
async def get_connector_login(
    integration_id: str, user_id: str = Depends(get_user_id)
) -> CliLoginState | None:
    log.set(user={"id": user_id}, integration={"id": integration_id, "action": "cli_login_status"})
    state = await login_status(user_id, integration_id)
    log.set(outcome="success", login={"phase": state.phase if state else None})
    # The state carries the sign-in link and code the provider showed: reading it is audited.
    log.audit("connector cli login read", actor=user_id, resource=integration_id)
    return state


@router.post("/{integration_id}/cli-login/code", response_model=CliLoginState | None)
async def submit_connector_login_code(
    integration_id: str, payload: CliLoginCodeRequest, user_id: str = Depends(get_user_id)
) -> CliLoginState | None:
    log.set(
        user={"id": user_id},
        integration={"id": integration_id, "action": "cli_login_code"},
        login={"session": payload.session_id},
    )
    try:
        await submit_code(user_id, integration_id, payload.session_id, payload.code)
    except LoginUnavailableError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    log.set(outcome="success")
    log.audit(
        "connector cli login code submitted",
        actor=user_id,
        resource=integration_id,
        session=payload.session_id,
    )
    return await login_status(user_id, integration_id)


@router.delete("/{integration_id}/cli-login", response_model=CliLoginState | None)
async def cancel_connector_login(
    integration_id: str, user_id: str = Depends(get_user_id)
) -> CliLoginState | None:
    log.set(user={"id": user_id}, integration={"id": integration_id, "action": "cli_login_cancel"})
    await cancel_login(user_id, integration_id)
    log.set(outcome="success")
    log.audit("connector cli login cancelled", actor=user_id, resource=integration_id)
    return await login_status(user_id, integration_id)

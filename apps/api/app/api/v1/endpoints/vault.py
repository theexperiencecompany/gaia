"""Vault routes: list, save, replace, rename and delete items, revoke grants, and answer secret requests.

No route returns a value: responses carry what an item is and where it is used, never what it holds.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.v1.dependencies.oauth_dependencies import get_current_user
from app.api.v1.middleware.rate_limiter import limiter
from app.models.user_models import AuthenticatedUser
from app.schemas.vault import (
    CreateVaultItemRequest,
    SecretRequestPreview,
    SecretRequestSaved,
    SubmitSecretRequest,
    UpdateVaultItemRequest,
    VaultItemResponse,
    VaultItemsResponse,
)
from app.services.analytics_service import capture
from app.services.vault.consent import revoke_grant
from app.services.vault.items import (
    VaultItemInvalidError,
    VaultItemNotFoundError,
    create_item,
    delete_item,
    list_items,
    update_item,
)
from app.services.vault.kinds import VAULT_KIND_SPECS
from app.services.vault.request_links import (
    SecretRequestNotFoundError,
    open_link,
    owned_request,
)
from app.services.vault.requests import preview, submit
from shared.py.analytics import UserId
from shared.py.analytics.catalog.vault import VaultGrantRevoked, VaultItemDeleted, VaultItemSaved
from shared.py.wide_events import log

router = APIRouter()

_NOT_FOUND = "No such vault item"
_REQUEST_GONE = "This request has expired or was already used"


@router.get("/vault/items")
async def list_vault_items(
    user: AuthenticatedUser = Depends(get_current_user),
) -> VaultItemsResponse:
    log.set(user={"id": user.user_id}, vault={"operation": "list"})
    items = await list_items(user.user_id)
    log.set_ns("vault", count=len(items))
    return VaultItemsResponse(items=items, kinds=VAULT_KIND_SPECS)


@router.post("/vault/items", status_code=status.HTTP_201_CREATED)
async def create_vault_item(
    payload: CreateVaultItemRequest,
    user: AuthenticatedUser = Depends(get_current_user),
) -> VaultItemResponse:
    log.set(user={"id": user.user_id}, vault={"operation": "create", "kind": payload.kind})
    try:
        item = await create_item(user.user_id, payload)
    except VaultItemInvalidError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    capture(
        UserId(user.user_id), VaultItemSaved(kind=item.kind.value, via="settings", replaced=False)
    )
    log.set_ns("vault", item_id=item.id)
    return item


@router.patch("/vault/items/{item_id}")
async def update_vault_item(
    item_id: str,
    payload: UpdateVaultItemRequest,
    user: AuthenticatedUser = Depends(get_current_user),
) -> VaultItemResponse:
    log.set(user={"id": user.user_id}, vault={"operation": "update", "item_id": item_id})
    try:
        item = await update_item(user.user_id, item_id, payload)
    except VaultItemNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND) from e
    except VaultItemInvalidError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    if payload.secret is not None:
        capture(
            UserId(user.user_id),
            VaultItemSaved(kind=item.kind.value, via="settings", replaced=True),
        )
    log.set_ns("vault", replaced=payload.secret is not None)
    return item


@router.delete("/vault/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_vault_item(
    item_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    log.set(user={"id": user.user_id}, vault={"operation": "delete", "item_id": item_id})
    try:
        kind = await delete_item(user.user_id, item_id)
    except VaultItemNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND) from e
    capture(UserId(user.user_id), VaultItemDeleted(kind=kind.value))
    log.set_ns("vault", kind=kind)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/vault/grants/{grant_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_vault_grant(
    grant_id: int,
    user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    log.set(user={"id": user.user_id}, vault={"operation": "revoke", "grant_id": grant_id})
    kind = await revoke_grant(user.user_id, grant_id)
    if kind is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No such grant")
    capture(UserId(user.user_id), VaultGrantRevoked(kind=kind.value))
    log.set_ns("vault", kind=kind)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/vault/requests/{request_id}")
async def get_secret_request(
    request_id: str,
    user: AuthenticatedUser = Depends(get_current_user),
) -> SecretRequestPreview:
    log.set(user={"id": user.user_id}, vault={"operation": "request_preview"})
    try:
        shown = await preview(await owned_request(user.user_id, request_id))
    except SecretRequestNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_REQUEST_GONE) from e
    log.set_ns("vault", request_kind=shown.kind)
    return shown


@router.get("/vault/links/{code}")
@limiter.limit("20/minute")
async def open_secret_link(
    request: Request,  # noqa: ARG001 -- slowapi's @limiter.limit requires request in the handler signature
    code: str,
    user: AuthenticatedUser = Depends(get_current_user),
) -> SecretRequestPreview:
    """Open a one-time link's request and spend the link; it opens only for the user it was sent to."""
    log.set(user={"id": user.user_id}, vault={"operation": "link_open"})
    try:
        shown = await preview(await open_link(user.user_id, code))
    except SecretRequestNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_REQUEST_GONE) from e
    log.set_ns("vault", request_kind=shown.kind)
    return shown


@router.post("/vault/requests/{request_id}")
@limiter.limit("20/minute")
async def submit_secret_request(
    request: Request,  # noqa: ARG001 -- slowapi's @limiter.limit requires request in the handler signature
    request_id: str,
    payload: SubmitSecretRequest,
    user: AuthenticatedUser = Depends(get_current_user),
) -> SecretRequestSaved:
    log.set(user={"id": user.user_id}, vault={"operation": "request_submit"})
    try:
        pending = await owned_request(user.user_id, request_id)
    except SecretRequestNotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_REQUEST_GONE) from e
    saved = await submit(pending, payload.values, add_hosts=payload.add_hosts)
    log.set_ns("vault", request_kind=pending.target.kind, outcome=saved.status)
    return saved

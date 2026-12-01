"""Secret requests, in Redis until saved or expired."""

from app.constants.vault import SECRET_REQUEST_KEY_PREFIX
from app.db.redis import delete_cache, get_cache, set_cache
from app.models.secret_request_models import SecretRequest


def _request_key(request_id: str) -> str:
    return f"{SECRET_REQUEST_KEY_PREFIX}{request_id}"


class SecretRequestRepository:
    async def save(self, request: SecretRequest, ttl: int) -> bool:
        return await set_cache(_request_key(request.id), request, ttl=ttl, model=SecretRequest)

    async def get(self, request_id: str) -> SecretRequest | None:
        return await get_cache(_request_key(request_id), SecretRequest)

    async def delete(self, request_id: str) -> None:
        await delete_cache(_request_key(request_id))


secret_request_repository = SecretRequestRepository()

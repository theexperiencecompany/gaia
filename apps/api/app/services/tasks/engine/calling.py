"""Another service calling a task's own link: checked, stored as an event, and answered at once."""

from collections.abc import Mapping
from datetime import datetime
import hashlib
import hmac
import json
import re

from app.constants.tasks import STRIPE_SIGNATURE_MAX_AGE, WebhookSigning
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import WebhookLink
from app.services.runtime.secrets_store import unseal
from app.services.tasks.engine.arriving import receive
from app.services.tasks.errors import link_not_found, request_refused
from app.utils.narrowing import is_json_object
from shared.py.ids import new_object_id

#: Where each way of signing puts its signature.
_SECRET_HEADER = "x-gaia-secret"  # nosec B105 -- a header's name, not a credential
_GITHUB_HEADER = "x-hub-signature-256"
_STRIPE_HEADER = "stripe-signature"
#: One name=value of Stripe's signature, "t=1700000000,v1=...".
_STRIPE_PART = re.compile(r"(\w+)=([^,]*)")
#: The key a Stripe event keeps its own id under.
_STRIPE_EVENT_ID = "id"
#: What services name one delivery by, so a delivery they send again counts once.
_DELIVERY_HEADERS = ("x-github-delivery", "webhook-id", "idempotency-key", "x-request-id")


@unit_of_work
async def call_link(
    path_token: str, headers: Mapping[str, str], body: bytes, now: datetime
) -> bool:
    """Take a request to a task's link; False when it was heard before or its task is not listening."""
    link = await task_trigger_repository.by_link(path_token)
    if link is None:
        raise link_not_found()
    await _check(link, headers, body, now)
    return await _keep(link, _said(body), _delivery(headers, body), now)


@unit_of_work
async def _keep(link: WebhookLink, payload: dict[str, object], key: str, now: datetime) -> bool:
    # pragma: no mutate start — a link names its own trigger and user
    trigger = await task_trigger_repository.get(link.trigger_id, user_id=link.user_id)
    # pragma: no mutate end
    if trigger is None:
        raise link_not_found()
    await task_trigger_repository.note_request(link.trigger_id, now)
    return await receive(trigger, key, payload, now)


async def _check(link: WebhookLink, headers: Mapping[str, str], body: bytes, now: datetime) -> None:
    """Refuse a request that is not signed the way its link asks for."""
    if link.signing is WebhookSigning.NONE:
        return
    if link.secret_encrypted is None:
        raise RuntimeError(f"webhook {link.trigger_id} is signed but keeps no secret")
    secret = await unseal(link.secret_encrypted)
    match link.signing:
        case WebhookSigning.SECRET:
            is_real = _same(headers.get(_SECRET_HEADER), secret)
        case WebhookSigning.GITHUB:
            is_real = _same(headers.get(_GITHUB_HEADER), f"sha256={_hmac(secret, body)}")
        case WebhookSigning.STRIPE:
            is_real = _is_stripes(headers.get(_STRIPE_HEADER), secret, body, now)
    if not is_real:
        raise request_refused()


def _is_stripes(header: str | None, secret: str, body: bytes, now: datetime) -> bool:
    """Check Stripe's timestamped signature; an old one is someone playing it back."""
    parts = _STRIPE_PART.findall(header) if header is not None else []
    at = next((value for name, value in parts if name == "t"), None)
    if at is None or not at.isdecimal():
        return False
    if abs(now.timestamp() - int(at)) > STRIPE_SIGNATURE_MAX_AGE.total_seconds():
        return False
    expected = _hmac(secret, at.encode() + b"." + body)
    return any(_same(value, expected) for name, value in parts if name == "v1")


def _hmac(secret: str, signed: bytes) -> str:
    return hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()


def _same(given: str | None, expected: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), expected.encode())


def _delivery(headers: Mapping[str, str], body: bytes) -> str:
    """Name the request: by the service's own id, by Stripe's event id, else as one of its own."""
    for name in _DELIVERY_HEADERS:
        if named := headers.get(name):
            return f"{name}:{named}"
    if _STRIPE_HEADER in headers and isinstance(event_id := _said(body).get(_STRIPE_EVENT_ID), str):
        return f"stripe:{event_id}"
    return f"request:{new_object_id()}"


def _said(body: bytes) -> dict[str, object]:
    """Read a request's body: a JSON object as it is, anything else under body."""
    text = body.decode(errors="replace").replace("\x00", "")
    try:
        said = json.loads(text)
    except ValueError:
        return {"body": text}
    return said if is_json_object(said) else {"body": said}

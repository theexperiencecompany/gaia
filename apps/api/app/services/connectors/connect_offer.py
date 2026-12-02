"""How a connector's connect is offered: the card's wording, and the link a chat user is sent."""

from app.constants.connectors import CONNECTOR_CHAT_CONNECT_TASK
from app.models.connector_auth import AuthMethod, CliLoginAuth, KeyAuth
from app.models.connector_models import ConnectorSpec
from app.schemas.vault import ConnectorKeyTarget
from app.services.vault.request_links import send_connect_secret_link
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


def _key_labels(method: KeyAuth) -> str:
    return " and ".join(field.label for field in method.fields)


def _auth_method_phrase(method: AuthMethod) -> str:
    if isinstance(method, CliLoginAuth):
        return "sign in through the CLI's own login"
    return f"enter the {_key_labels(method)}"


def connector_card_offer(spec: ConnectorSpec) -> str:
    """Say what the connect card of spec offers, in the card's own order, for the agent to relay."""
    first, *others = spec.auth
    if not others and isinstance(first, KeyAuth):
        return f"asks them for the {_key_labels(first)}"
    alternatives = " or ".join(_auth_method_phrase(method) for method in others)
    return f"lets them {_auth_method_phrase(first)} (the default) or {alternatives} instead"


async def send_connect_link(
    spec: ConnectorSpec,
    *,
    user_id: str,
    conversation_id: str,
    integration_id: str,
    integration_name: str,
    ask_id: str,
) -> str:
    """Send a chat user their way to connect spec and name what was sent.

    The key page's link goes now, ahead of the run's end. A CLI sign-in takes seconds to
    produce its link, so a worker job starts it and tells it as it comes.
    """
    if isinstance(spec.auth[0], CliLoginAuth):
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            CONNECTOR_CHAT_CONNECT_TASK,
            user_id,
            conversation_id,
            integration_id,
        )
        return "sign-in link"
    await send_connect_secret_link(
        ConnectorKeyTarget(integration_id=integration_id),
        user_id=user_id,
        conversation_id=conversation_id,
        integration_name=integration_name,
        ask_id=ask_id,
    )
    return "link where they add their key"

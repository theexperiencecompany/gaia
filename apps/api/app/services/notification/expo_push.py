"""Expo's push service: send to a user's phones, then read whether Apple and Google took it.

Expo answers a send with one ticket per phone, which only says Expo has the message. The
receipt, ready about 15 minutes later, says whether it reached Apple or Google, and is
where an uninstalled app usually shows up.
"""

from collections.abc import Mapping, Sequence

import httpx

from app.constants.log_tags import LogTag
from app.constants.notifications import (
    EXPO_DEVICE_GONE_ERROR,
    EXPO_PUSH_RECEIPTS_URL,
    EXPO_PUSH_SEND_URL,
    EXPO_PUSH_TIMEOUT_SECONDS,
)
from app.constants.push_policy import Loudness
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.device_tokens import device_token_repository
from app.models.device_token_models import PlatformType
from app.models.push_models import (
    ExpoReceipt,
    ExpoReceipts,
    ExpoTicket,
    ExpoTickets,
    PushMessage,
)
from app.services.delivery.chat_channel import phones_in_reach
from shared.py.wide_events import log


class ExpoUnavailableError(Exception):
    """Expo could not take the request now; the same request may go through later."""


async def _post(url: str, body: object) -> bytes:
    """Post to Expo; ExpoUnavailableError when trying again may help, any other refusal is raised as it is."""
    try:
        async with httpx.AsyncClient(timeout=EXPO_PUSH_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=body)
    except httpx.TransportError as error:
        raise ExpoUnavailableError(f"{type(error).__name__}: {error}") from error
    if response.status_code == httpx.codes.TOO_MANY_REQUESTS or response.is_server_error:
        raise ExpoUnavailableError(f"Expo answered {response.status_code}")
    response.raise_for_status()
    return response.content


async def send_to_phones(message: PushMessage) -> dict[str, str]:
    """Send message to every phone the user has now; return each accepted ticket's id and its push token.

    A resent message replaces the first on the phone, since both carry the notification's id.
    """
    tokens = await phones_in_reach(message.data.user_id)
    if not tokens:
        return {}
    unread = await conversation_repository.count_unread(message.data.user_id)
    body = {**_expo_message(message), "badge": unread}
    return await _send(tokens, body)


async def set_badge(user_id: str) -> int:
    """Set the unread count on the app icon of the user's iPhones, saying nothing; return how many Expo took it for.

    Android has no such count: its icon shows the notifications still in the list.
    """
    tokens = await phones_in_reach(user_id, platform=PlatformType.IOS)
    if not tokens:
        return 0
    unread = await conversation_repository.count_unread(user_id)
    return len(await _send(tokens, {"badge": unread}))


async def _send(tokens: list[str], body: Mapping[str, object]) -> dict[str, str]:
    """Send body to every token; return each accepted ticket's id and its push token."""
    content = await _post(EXPO_PUSH_SEND_URL, [{"to": token, **body} for token in tokens])
    answers = list(zip(tokens, ExpoTickets.model_validate_json(content).data, strict=True))
    await _settle(answers)
    return {ticket.id: token for token, ticket in answers if ticket.id is not None}


def _expo_message(message: PushMessage) -> dict[str, object]:
    """Return the message as Expo takes it; one field serves iOS, its neighbour Android."""
    same = message.replaces or message.data.notification_id
    return {
        **({"title": message.title} if message.title else {}),
        "body": message.body,
        "interruptionLevel": message.loudness.value,
        **({"sound": "default"} if message.sound else {}),
        "priority": "normal" if message.loudness is Loudness.QUIET else "high",
        "channelId": message.channel.value,
        "categoryId": message.category.value,
        "collapseId": same,
        "tag": same,
        **({"threadId": message.data.conversation_id} if message.data.conversation_id else {}),
        "ttl": message.ttl_seconds,
        "data": message.data.model_dump(exclude_none=True),
    }


async def fetch_receipts(tickets: dict[str, str]) -> dict[str, ExpoReceipt]:
    """Return the receipts Expo has for these tickets; one still missing is not ready."""
    content = await _post(EXPO_PUSH_RECEIPTS_URL, {"ids": list(tickets)})
    return ExpoReceipts.model_validate_json(content).data


async def settle_receipts(tickets: dict[str, str], receipts: dict[str, ExpoReceipt]) -> bool:
    """Retire the phones Apple or Google say are gone, and report every other refusal; True when any phone took it."""
    return await _settle([(tickets[ticket_id], receipt) for ticket_id, receipt in receipts.items()])


async def _settle(answers: Sequence[tuple[str, ExpoTicket | ExpoReceipt]]) -> bool:
    gone: list[str] = []
    refused = [(token, answer) for token, answer in answers if answer.status == "error"]
    for token, answer in refused:
        code = answer.details.error if answer.details else None
        if code == EXPO_DEVICE_GONE_ERROR:
            gone.append(token)
        else:
            log.error(
                f"{LogTag.NOTIFICATION} Expo refused a push", code=code, reason=answer.message
            )
    if gone:
        await device_token_repository.deactivate(gone)
    return len(refused) < len(answers)

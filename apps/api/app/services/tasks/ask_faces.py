"""The faces of the people an ask is about: their photo from the user's own contacts or Gravatar, else their company's mark."""

from datetime import UTC, datetime

from app.models.task_ask_models import AskFaces
from app.models.task_models import TaskAsk
from app.services.email_profile_service import fetch_email_profiles
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import nothing_asked

#: Past a few people nobody is told apart by a face.
_FACES_MAX = 5


async def faces_for(user_id: str, task_id: str) -> AskFaces:
    """Return a picture of each person a task's ask names; raise when it asks for nothing right now."""
    ask = (await asks_of(user_id, datetime.now(UTC))).get(task_id)
    if ask is None:
        raise nothing_asked()
    people = _people_of(ask)
    if len(people) > _FACES_MAX:
        return AskFaces(faces={})
    found = await fetch_email_profiles(user_id, people)
    return AskFaces(
        faces={address: known.favicon for address, known in found.items() if known.favicon}
    )


def _people_of(ask: TaskAsk) -> list[str]:
    """Return the addresses on an ask, each once: who wrote, and who it goes to."""
    named = [
        ask.mail.from_address if ask.mail is not None else None,
        *(ask.draft.to if ask.draft is not None else []),
        *(action.to for action in ask.actions),
    ]
    return list(dict.fromkeys(address for address in named if address and "@" in address))

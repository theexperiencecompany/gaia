"""The files a reply delivers: the session artifacts its work wrote that the replying model attached."""

from collections.abc import Collection, Iterable
import re

from app.constants.chat import ARTIFACT_CARD
from app.models.artifact_models import ArtifactCard
from shared.py.conversation_wire import ReplyFile, ToolDataEntry

# A path as the worker reports it: under its sandbox session's artifacts/, or under artifacts/.
_WORKSPACE_PREFIX = re.compile(r"^(?:/workspace/sessions/[^/]+/)?(?:\./)?(?:artifacts/)?")


def artifact_path(reported: str) -> str:
    """Return the artifacts-relative path a card stores for a path as a worker reports it."""
    return _WORKSPACE_PREFIX.sub("", reported, count=1)


def reply_files(
    cards: Iterable[ToolDataEntry], attached: Collection[str] | None, opens_at: str
) -> tuple[ReplyFile, ...]:
    """Return each attached path the cards wrote, once, in the order they were written, each opening on opens_at and carrying its link.

    None means no selection was recorded (a reply from before attaching): every file the cards wrote.
    """
    chosen = None if attached is None else {artifact_path(path) for path in attached}
    files: dict[str, ReplyFile] = {}
    for card in cards:
        if card["tool_name"] != ARTIFACT_CARD:
            continue
        written = ArtifactCard.model_validate(card["data"])
        if chosen is not None and written.path not in chosen:
            continue
        if written.event != "upsert":
            files.pop(written.path, None)
            continue
        held = files.get(written.path)
        if held is None:
            files[written.path] = ReplyFile(
                path=written.path,
                content_type=written.content_type,
                opens_at=opens_at,
                short_url=written.short_url,
            )
        elif written.short_url is not None:
            # A reconcile card carries no link; the newest write that attached one names it.
            files[written.path] = held.model_copy(update={"short_url": written.short_url})
    return tuple(files.values())

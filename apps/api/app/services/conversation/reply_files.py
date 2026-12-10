"""The files a reply delivers: the session artifacts its run and the work it narrates wrote that its own text names."""

from collections.abc import Iterable
import re

from app.constants.chat import ARTIFACT_CARD
from app.models.artifact_models import ArtifactCard
from app.models.short_link_models import ShortLinkTargetType, WorkspaceFileTarget
from app.services.links.placeholder_tokens import PLACEHOLDER, short_id, token_short_id
from shared.py.conversation_wire import ReplyFile, ToolDataEntry

# A path as the agent writes it: bare, under artifacts/, or under its sandbox session's artifacts/.
_PATH_PREFIX = r"(?:/workspace/sessions/[^/\s`()]+/)?(?:\.?/)?(?:artifacts/)?"


def _names(text: str, file: ReplyFile, link_ids: set[str], conversation_id: str) -> bool:
    """Say whether text names the file by its whole path or by a placeholder of its link, current or legacy."""
    if file.short_url is not None:
        target = WorkspaceFileTarget(
            type=ShortLinkTargetType.WORKSPACE_FILE, conversation_id=conversation_id, path=file.path
        )
        if short_id(target) in link_ids:
            return True
    # The path stands alone: not the tail of a longer path or name, nor the head of one with another extension.
    return (
        re.search(rf"(?<![\w./-]){_PATH_PREFIX}{re.escape(file.path)}(?![\w-]|\.\w)", text)
        is not None
    )


def reply_files(
    cards: Iterable[ToolDataEntry], text: str, conversation_id: str, opens_at: str
) -> tuple[ReplyFile, ...]:
    """Return each file the cards wrote that text names, once per path, in the order they were written, each opening on opens_at and carrying its link."""
    files: dict[str, ReplyFile] = {}
    link_ids = {i for token in PLACEHOLDER.findall(text) if (i := token_short_id(token))}
    for card in cards:
        if card["tool_name"] != ARTIFACT_CARD:
            continue
        written = ArtifactCard.model_validate(card["data"])
        if written.event != "upsert":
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
    return tuple(f for f in files.values() if _names(text, f, link_ids, conversation_id))

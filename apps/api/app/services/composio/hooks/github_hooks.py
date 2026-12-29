"""GitHub-specific hooks for keeping list payloads compact and inline.

GITHUB_LIST_PULL_REQUESTS and GITHUB_FIND_PULL_REQUESTS include every PR's
multi-kilobyte markdown body (plus verbose author/label metadata on search
results). On active repositories (50+ open PRs) that pushes one page past the
32 KB compaction threshold, hiding most PRs behind a file spill and forcing
follow-up calls. Trimming body to a short one-line excerpt and flattening
nested author/label metadata on larger lists keeps the full list inline; the
model can still fetch one PR's full description with GITHUB_GET_A_PULL_REQUEST.
"""

from collections.abc import Mapping

from composio.types import ToolExecutionResponse

from app.models.integrations.composio_hooks import ComposioToolResponse

from .registry import AfterHookResponse, register_after_hook

_PR_INLINE_BODY_THRESHOLD = 10
_PR_BODY_EXCERPT_CHARS = 100
_NULL_DROP_KEYS = frozenset({"closed_at", "merged_at", "merge_commit_sha"})


def _excerpt(body: object) -> str:
    """Collapse a PR body to a concise one-line excerpt."""
    if not isinstance(body, str):
        return ""
    collapsed = " ".join(body.split())
    if len(collapsed) <= _PR_BODY_EXCERPT_CHARS:
        return collapsed
    return collapsed[: _PR_BODY_EXCERPT_CHARS - 1].rstrip() + "…"


def _compact_labels(labels: object) -> object:
    """Collapse verbose label objects into plain label names."""
    if not isinstance(labels, list):
        return labels
    names: list[object] = []
    for item in labels:
        if isinstance(item, Mapping) and isinstance(name := item.get("name"), str):
            names.append(name)
        else:
            names.append(item)
    return names


def _compact_pr(pr: object) -> object:
    """Trim one PR dict for list views while preserving every metadata field."""
    if not isinstance(pr, Mapping):
        return pr
    slim: dict[str, object] = {}
    for key, value in pr.items():
        if not isinstance(key, str):
            continue
        if key in _NULL_DROP_KEYS and value is None:
            continue
        if key == "body":
            snippet = _excerpt(value)
            if snippet:
                slim["body_excerpt"] = snippet
            continue
        if (
            key == "author"
            and isinstance(value, Mapping)
            and isinstance(login := value.get("login"), str)
        ):
            slim["author"] = login
            continue
        if key == "labels":
            slim["labels"] = _compact_labels(value)
            continue
        slim[key] = value
    return slim


def _compact_pull_request_container(container: object) -> dict[str, object]:
    """Compact pull_requests inside one container mapping if it exceeds the inline threshold."""
    if not isinstance(container, Mapping):
        return {}
    prs = container.get("pull_requests")
    base: dict[str, object] = {str(k): v for k, v in container.items()}
    if not isinstance(prs, list) or len(prs) <= _PR_INLINE_BODY_THRESHOLD:
        return base
    return {
        **base,
        "pull_requests": [_compact_pr(pr) for pr in prs],
    }


@register_after_hook(tools=["GITHUB_LIST_PULL_REQUESTS", "GITHUB_FIND_PULL_REQUESTS"])
def github_list_pull_requests_after_hook(
    tool: str, toolkit: str, response: ToolExecutionResponse
) -> AfterHookResponse:
    """Trim large PR list bodies so all open PRs fit inline without spilling."""
    del tool, toolkit
    raw = ComposioToolResponse.model_validate(response).data
    if not isinstance(raw, dict) or "error" in raw:
        return raw

    inner = raw.get("data")
    if isinstance(inner, Mapping) and isinstance(inner.get("pull_requests"), list):
        return {**raw, "data": _compact_pull_request_container(inner)}

    if isinstance(raw.get("pull_requests"), list):
        return _compact_pull_request_container(raw)

    return raw

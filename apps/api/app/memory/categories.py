"""The folder a memory files under, as the model named it and as it is stored."""

from app.constants.memory import CATEGORY_PATH_MAX_DEPTH

FALLBACK_CATEGORY_PATH = "general"


def clamp_category_path(path: str | None) -> str:
    """Normalize an LLM-chosen folder path to the maximum tree depth."""
    if not path:
        return FALLBACK_CATEGORY_PATH
    segments = [
        stripped
        for segment in path.split("/")
        if (stripped := segment.strip())
        and stripped not in {".", ".."}
        and "\\" not in stripped
        and "\x00" not in stripped
    ]
    return "/".join(segments[:CATEGORY_PATH_MAX_DEPTH]) or FALLBACK_CATEGORY_PATH

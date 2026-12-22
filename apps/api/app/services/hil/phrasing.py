"""The small wording helpers every approval description shares."""


def whole(text: str) -> str:
    """Return long text on one line and uncut: the user approves what it says, so every surface gets all of it."""
    return " ".join(text.split())


def humanise_key(key: str) -> str:
    """Turn an argument name like send_at or dry-run into a label like Send at."""
    return key.replace("_", " ").replace("-", " ").strip().capitalize()


def capitalise(text: str) -> str:
    """Upper-case the first letter only, leaving names like iOS inside alone."""
    return text[:1].upper() + text[1:]


def is_hidden_key(key: str) -> bool:
    """Ids and timezone fields mean nothing to the person deciding."""
    lowered = key.lower().replace("-", "_")
    return lowered == "id" or lowered.endswith(("_id", "_ids", "_tz")) or "timezone" in lowered

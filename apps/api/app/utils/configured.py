"""Reading an optional setting at the point that cannot work without it."""


def configured(value: str | None, name: str) -> str:
    """Return the setting's value, or fail naming the setting this deployment did not set."""
    if value is None:
        raise RuntimeError(f"{name} is not set")
    return value

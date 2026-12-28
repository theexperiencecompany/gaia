"""The app logos GAIA serves itself, because the outside one is missing, blurry or lost on a dark or light page.

own_logos.txt holds one app id a line, each with a picture at apps/web/public/images/apps/<id>.webp.
"""

from pathlib import Path

_OWN_LOGOS = frozenset(
    (Path(__file__).parent / "own_logos.txt").read_text(encoding="utf-8").split()
)


def own_logo(app_id: str) -> str | None:
    """Return the website path of the logo GAIA serves for an app, or None when the outside one is good."""
    return f"/images/apps/{app_id}.webp" if app_id in _OWN_LOGOS else None

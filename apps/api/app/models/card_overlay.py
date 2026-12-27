"""The CSS a holo card's overlay may be: one colour, or a gradient of colours.

A card is public and its overlay is rendered as a CSS background, so anything that could load a
URL is refused on write, and an older stored value outside the grammar reads as no overlay.
"""

from typing import Annotated

from pydantic import StringConstraints, ValidationError, ValidatorFunctionWrapHandler, WrapValidator

#: A card without an overlay.
NO_OVERLAY = "rgba(0,0,0,0)"
OVERLAY_MAX_LENGTH = 2000

_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_COMMA = " *, *"
_COLOR = rf"(?:#[0-9a-f]{{3,8}}|rgba?\({_NUMBER}(?:{_COMMA}{_NUMBER}){{2,3}}\))"
_STOP = rf"{_COLOR}(?: +{_NUMBER}%)?"
_SHAPE_WORD = f"(?:from|to|at|circle|ellipse|center|top|left|right|bottom|{_NUMBER}deg)"
_GRADIENT = (
    rf"(?:linear|radial|conic)-gradient\((?:{_SHAPE_WORD}(?: +{_SHAPE_WORD})*{_COMMA})?"
    rf"{_STOP}(?:{_COMMA}{_STOP})+\)"
)

CardOverlay = Annotated[
    str,
    StringConstraints(pattern=f"(?i)^(?:{_COLOR}|{_GRADIENT})$", max_length=OVERLAY_MAX_LENGTH),
]


def _no_overlay_if_refused(value: object, validate: ValidatorFunctionWrapHandler) -> str:
    try:
        overlay: str = validate(value)
    except ValidationError:
        return NO_OVERLAY
    return overlay


#: An overlay as stored: rows written before the grammar existed may hold any text.
StoredCardOverlay = Annotated[CardOverlay, WrapValidator(_no_overlay_if_refused)]

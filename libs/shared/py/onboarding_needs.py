"""Labels of the onboarding Q2 needs, read from the file the web wizard imports.

libs/shared/onboarding-needs.json is the single copy, so an email quoting a pick
uses the words the user tapped.
"""

from importlib.resources import files
import json
from typing import cast

NEED_LABELS = cast(
    "dict[str, str]",
    json.loads((files("shared") / "onboarding-needs.json").read_text(encoding="utf-8")),
)

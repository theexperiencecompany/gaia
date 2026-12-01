"""Where a key method's values go: {name} templates, the env vars they fill, the files they write.

A template names a value as {name}; any other brace (a JSON template's) is literal text. A
config path is a file or dir under the runner's home where a tool keeps its config.
"""

from collections.abc import Iterable, Mapping
import re
from typing import Annotated

from pydantic import AfterValidator, Field

from app.constants.connectors import (
    CREDENTIAL_DENIED_DIRS,
    CREDENTIAL_HOME_FILES,
    CREDENTIAL_LOCAL_DATA_DIRS,
)

FIELD_NAME_PATTERN = r"[a-z][a-z0-9_]{0,31}"
_PLACEHOLDER_RE = re.compile(rf"\{{({FIELD_NAME_PATTERN})\}}")
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_LOCAL_DIR = ".local"


def template_values(template: str) -> set[str]:
    """Return the value names a template takes as {name}."""
    return set(_PLACEHOLDER_RE.findall(template))


def render_template(template: str, values: Mapping[str, str]) -> str:
    """Fill each {name} with its value; the spec's validation guarantees every name is there."""
    return _PLACEHOLDER_RE.sub(lambda match: values[match.group(1)], template)


def check_env_names(names: Iterable[str]) -> None:
    """Refuse an environment variable name a shell would not take."""
    for name in names:
        if not _ENV_NAME_RE.fullmatch(name):
            raise ValueError(f"invalid environment variable name {name!r}")


def _config_location(value: str) -> str:
    """Refuse a home path a shell or an interpreter would read as code."""
    parts = value.removeprefix("~/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("path may not contain empty, . or .. segments")
    if len(parts) == 1:
        if parts[0] not in CREDENTIAL_HOME_FILES:
            raise ValueError(
                f"a home file must be one of {sorted(CREDENTIAL_HOME_FILES)}; "
                "put other config in its tool's dot-directory, e.g. ~/.config/<tool>/"
            )
    elif parts[0] == _LOCAL_DIR:
        if len(parts) < 3 or parts[1] not in CREDENTIAL_LOCAL_DATA_DIRS:
            raise ValueError("under ~/.local only a tool's dir in share/ or state/ may hold config")
    elif not parts[0].startswith(".") or parts[0] in CREDENTIAL_DENIED_DIRS:
        raise ValueError(
            f"path must be in a tool's dot-directory other than {sorted(CREDENTIAL_DENIED_DIRS)}"
        )
    return value


# A file or dir under the runner's home where a tool keeps its config.
ConfigPath = Annotated[
    str,
    Field(min_length=3, max_length=200, pattern=r"^~/[A-Za-z0-9._/-]+$"),
    AfterValidator(_config_location),
]

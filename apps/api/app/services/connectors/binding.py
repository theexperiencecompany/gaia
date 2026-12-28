"""Bind a user's credential into one runner call: where each value goes, and every value to scrub.

A key's fields fill the method's templates. A CLI login's captured files are written back
where the CLI left them, and read again after the call so a CLI that refreshes its own
token keeps working.
"""

import base64
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
import re
import sqlite3

from app.constants.connectors import FILE_SECRET_MIN_CHARS
from app.models.connector_auth import (
    FieldInput,
    KeyAuth,
)
from app.models.connector_auth_templates import (
    render_template,
    template_values,
)
from app.models.connector_credentials import (
    CliLoginCredential,
    ConnectorCredential,
    KeyCredential,
)
from app.models.connector_models import ConnectorSpec, RestConnectorSpec
from app.services.connectors.rest_call import RestAuth
from app.services.connectors.runner import CapturedFiles, RunnerFile
from shared.py.wide_events import log

# A run of characters a token, a JWT or a base64 key is made of; "=" only as padding, so
# a KEY=value line or npm's _authToken= gives up the value alone.
_TOKEN_RUN_RE = re.compile(rf"[A-Za-z0-9+/_.\-]{{{FILE_SECRET_MIN_CHARS},}}={{0,2}}")
_CHAR_CLASSES = (str.islower, str.isupper, str.isdigit)
# A SQLite file's adjacent cells sit side by side on disk, so its tokens are read cell by cell.
_SQLITE_HEADER = b"SQLite format 3\x00"
_BASIC_AUTH_HEADER = "Authorization"


class CredentialMismatchError(LookupError):
    """Raised when a stored credential's kind is no method of the spec it is bound to."""


@dataclass(frozen=True)
class Binding:
    """One call's credential: env and files for the runner, paths to read back, values to scrub."""

    env: dict[str, str] = field(repr=False)
    files: tuple[RunnerFile, ...] = field(repr=False)
    capture_paths: tuple[str, ...]
    secrets: tuple[str, ...] = field(repr=False)
    # The user's own host, which this credential may reach beside the spec's hosts.
    user_hosts: tuple[str, ...] = ()
    # A REST connector's: its call is sent from this process, so it has no env or files.
    rest: RestAuth | None = None


def secrets_in_file(content: bytes) -> list[str]:
    """Return each token-shaped run in a config file: mixed-case or alphanumeric, so no lowercase path."""
    texts = [content.decode(errors="ignore")]
    if content.startswith(_SQLITE_HEADER):
        texts.extend(_sqlite_cells(content))
    return [
        run
        for text in texts
        for run in _TOKEN_RUN_RE.findall(text)
        if sum(any(c(ch) for ch in run) for c in _CHAR_CLASSES) >= 2
    ]


def _sqlite_cells(content: bytes) -> Iterator[str]:
    """Yield every text or blob cell of a SQLite file, each on its own."""
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(content)
        listing = "SELECT name FROM sqlite_master WHERE type='table'"  # pragma: no mutate — SQL keywords are case-blind
        tables = [row[0] for row in db.execute(listing)]
        for table in tables:
            quoted = table.replace('"', '""')
            # Safe to splice: a table name the file holds, quoted as an identifier, in a throwaway copy.
            select = f'SELECT * FROM "{quoted}"'  # noqa: S608  # nosec B608
            for row in db.execute(select):
                for cell in row:
                    if isinstance(cell, bytes):
                        yield cell.decode(errors="ignore")
                    elif isinstance(cell, str):
                        yield cell
    except sqlite3.DatabaseError as error:
        # Its raw runs are still scrubbed; a token glued to its neighbour cell may not be.
        log.error("connector login file is not a readable SQLite database", error=str(error))
    finally:
        db.close()


def bind(spec: ConnectorSpec, credential: ConnectorCredential) -> Binding:
    """Bind the credential the way the spec's method for its kind says."""
    match credential:
        case KeyCredential():
            if spec.key is None:
                raise CredentialMismatchError("the spec no longer offers a key")
            bound = _bind_key(spec, spec.key, credential.values)
            return replace(bound, user_hosts=tuple(spec.user_hosts(credential)))
        case CliLoginCredential():
            if spec.cli_login is None:
                raise CredentialMismatchError("the spec no longer offers a CLI login")
            files = tuple(RunnerFile(path, content) for path, content in credential.files.items())
            return Binding(
                env=dict(spec.cli_login.env),
                files=files,
                capture_paths=tuple(spec.cli_login.captures),
                secrets=tuple(s for f in files for s in secrets_in_file(f.content)),
            )


def _bind_key(spec: ConnectorSpec, method: KeyAuth, values: dict[str, str]) -> Binding:
    secrets = [values[name] for name in method.secret_names()]
    secrets += [
        run
        for f in method.fields
        if f.input is FieldInput.FILE
        for run in secrets_in_file(values[f.name].encode())
    ]
    if isinstance(spec, RestConnectorSpec):
        templates = {**method.headers}
        if method.basic is not None:
            templates[_BASIC_AUTH_HEADER] = f"{method.basic.username}:{method.basic.password}"
        headers = {name: render_template(t, values) for name, t in templates.items()}
        if method.basic is not None:
            pair = headers[_BASIC_AUTH_HEADER].encode()
            headers[_BASIC_AUTH_HEADER] = f"Basic {base64.b64encode(pair).decode()}"
        query = {name: render_template(t, values) for name, t in method.query.items()}
        # A rendered value is a secret when a secret field went into it, never for an id alone.
        holds_secret = method.secret_names()
        secrets += [
            rendered
            for source, rendered in (
                *((templates[n], headers[n]) for n in headers),
                *((method.query[n], query[n]) for n in query),
            )
            if template_values(source) & holds_secret
        ]
        return Binding(
            env={},
            files=(),
            capture_paths=(),
            secrets=tuple(secrets),
            rest=RestAuth(spec.base_url(values), headers, query),
        )
    return Binding(
        env={name: render_template(t, values) for name, t in method.env.items()},
        files=tuple(
            RunnerFile(f.path, render_template(f.template, values).encode()) for f in method.files
        ),
        capture_paths=(),
        secrets=tuple(secrets),
    )


def refreshed_login(
    credential: ConnectorCredential, captured: CapturedFiles | None
) -> CliLoginCredential | None:
    """Return the login as the CLI left it after a call, when that differs from what was stored."""
    if not isinstance(credential, CliLoginCredential) or not captured:
        return None
    if captured == credential.files:
        return None
    return CliLoginCredential(files=captured)

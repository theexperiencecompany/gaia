"""What a text column holds when it is neither a foreign key nor a closed set.

An id column that references nothing of ours, or a text column whose name reads like a closed
set but stays open, says why in its own definition: spread one of these into its mapped_column.
Each writes a Postgres column comment naming the kind, and tests/meta/test_schema_guards.py
reads the kind off column.info instead of an exception list.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict


class ColumnKind(StrEnum):
    """Why a column that looks like a reference or a closed set is neither."""

    EXTERNAL_ID = "external_id"
    OWN_HANDLE = "own_handle"
    PROCESS_ID = "process_id"
    PROVIDER_VOCABULARY = "provider_vocabulary"
    FREE_LABEL = "free_label"


class IdIssuer(StrEnum):
    """The outside system whose ids or value set a column holds."""

    CHAT_PLATFORM = "chat platform"
    DODO = "Dodo"
    APPLE = "App Store"
    SELLER = "seller the row names"
    E2B = "E2B"
    BROWSER_HOST = "browser host"
    COMPOSIO = "Composio"
    MCP_SERVER = "MCP server"
    OAUTH_CLIENT = "OAuth client registration"
    VOICE_PROVIDER = "voice provider"
    MODEL_PROVIDER = "model provider"
    CONNECT_DAEMON = "connect daemon"
    CLIENT_DEVICE = "client device"
    INTEGRATION = "integration the row names"


class Process(StrEnum):
    """A unit of work that has an id but never a row."""

    ARQ_JOB = "an ARQ job"
    HTTP_REQUEST = "an HTTP request"
    AGENT_RUN = "an agent run"
    WORK_ITEM = "a background work item"
    STREAMING_REPLY = "a reply still streaming"


class Author(StrEnum):
    """Who writes a free label."""

    INTEGRATION_CREATOR = "integration's creator"
    MODEL = "model"
    RUN_CHECK = "check that judged the run"


class Reader(StrEnum):
    """Who reads a recorded fact, since the app itself never does."""

    OPERATOR_QUERIES = "operator queries"
    EXPORT_BACK = "the rollback export-back"


#: The column.info key a declared kind sits under.
DECLARED = "declared_kind"
#: The column.info key a recorded fact's reader sits under.
RECORDED = "recorded_fact"
#: The column.info key that marks a column the self-host CLI reads and writes itself.
CLI_OWNED = "cli_owned"
#: The column.info key that marks a column the next release drops.
LEAVING = "leaving"


@dataclass(frozen=True)
class DeclaredKind:
    """A column's declared kind and, where it has one, whose ids or values it holds."""

    kind: ColumnKind
    owner: str | None = None


class KindOptions(TypedDict):
    """The mapped_column keyword arguments that declare a column's kind."""

    info: dict[str, object]
    comment: str


def _declare(kind: ColumnKind, owner: str | None, comment: str) -> KindOptions:
    return {"info": {DECLARED: DeclaredKind(kind, owner)}, "comment": comment}


def external_id(issuer: IdIssuer) -> KindOptions:
    """Declare an id another system issues."""
    return _declare(ColumnKind.EXTERNAL_ID, issuer, f"An id the {issuer} issues; not a row of ours")


def own_handle() -> KindOptions:
    """Declare the row's own identifier or public handle."""
    return _declare(ColumnKind.OWN_HANDLE, None, "This row's own handle; it references nothing")


def process_id(process: Process) -> KindOptions:
    """Declare the id of a unit of work that is never a row."""
    return _declare(ColumnKind.PROCESS_ID, process, f"The id of {process}; those are not rows")


def provider_vocabulary(issuer: IdIssuer) -> KindOptions:
    """Declare text whose value set another system owns."""
    return _declare(
        ColumnKind.PROVIDER_VOCABULARY, issuer, f"Values the {issuer} defines; the set is theirs"
    )


def free_label(author: Author) -> KindOptions:
    """Declare a label a person or a model writes, with no fixed set."""
    return _declare(ColumnKind.FREE_LABEL, author, f"A label the {author} writes; no fixed set")


class RecordedOptions(TypedDict):
    """The mapped_column keyword arguments that declare a recorded fact."""

    info: dict[str, object]
    comment: str


def recorded_fact(reader: Reader) -> RecordedOptions:
    """Declare a column the app writes for analysis and never reads back."""
    return {
        "info": {RECORDED: reader},
        "comment": f"Recorded for analysis by {reader}; the app writes it, SQL reads it",
    }


class CliOwnedOptions(TypedDict):
    """The mapped_column keyword arguments that declare a column the self-host CLI owns."""

    info: dict[str, object]
    comment: str


def cli_owned(meaning: str) -> CliOwnedOptions:
    """Declare a column the self-host CLI reads and writes with psql, before any app container runs."""
    return {
        "info": {CLI_OWNED: True},
        "comment": f"{meaning}; read and written by the self-host CLI (packages/cli/src/upgrades/record.ts)",
    }


class LeavingOptions(TypedDict):
    """The mapped_column keyword arguments that declare a column the next release drops."""

    info: dict[str, object]


def leaving() -> LeavingOptions:
    """Declare a column no code uses any more, dropped once the release before this one is gone.

    Migrations run while the old release still serves, and it selects the column by name: a drop
    in the release that stops using it fails every read of the table until the rollout ends.
    """
    return {"info": {LEAVING: True}}

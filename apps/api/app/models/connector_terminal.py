"""What a connector's CLI printed, as the terminal view shows it: the command, its output, how it ended."""

from app.schemas.common import ResponseModel


class ConnectorTerminal(ResponseModel):
    """One command and what it printed, scrubbed of the connector's secrets before it is built."""

    command: str
    stdout: str
    stderr: str
    # None while the command still runs.
    exit_code: int | None = None
    # Whose command it was, so a row about something else (an approval) can still show it.
    connector_name: str | None = None
    icon_url: str | None = None


def terminal_of(artifact: object) -> ConnectorTerminal | None:
    """Return the terminal a tool attached to its result as its artifact, or None when it attached none.

    Other tools attach other mappings (activate_integration's record), so only one naming a command is a terminal.
    """
    if isinstance(artifact, dict) and "command" in artifact:
        return ConnectorTerminal.model_validate(artifact)
    return None

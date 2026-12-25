"""A tool attaches a connector call's terminal as its artifact; only a mapping of that shape is one."""

import pytest

from app.models.connector_terminal import ConnectorTerminal, terminal_of


def test_a_mapping_artifact_is_read_as_the_terminal_it_describes() -> None:
    artifact = {"command": "gh auth status", "stdout": "ok", "stderr": "", "exit_code": 0}

    assert terminal_of(artifact) == ConnectorTerminal(
        command="gh auth status", stdout="ok", stderr="", exit_code=0
    )


@pytest.mark.parametrize("artifact", [None, "ok", ["gh"], 3])
def test_any_other_artifact_is_no_terminal(artifact: object) -> None:
    assert terminal_of(artifact) is None


def test_an_integration_activation_record_is_no_terminal() -> None:
    """Regression: a resumed run crashed reading activate_integration's artifact as a terminal."""
    assert terminal_of({"activated_integration": "resend"}) is None


def test_a_mapping_that_names_a_command_but_is_malformed_still_fails_loudly() -> None:
    with pytest.raises(ValueError, match="stdout"):
        terminal_of({"command": "gh auth status"})

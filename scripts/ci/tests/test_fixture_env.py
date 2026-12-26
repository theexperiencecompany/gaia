"""fixture-env.sh: the throwaway keys a stack without real secrets boots on, and never over a real one."""

from __future__ import annotations

from base64 import urlsafe_b64decode
import os
from pathlib import Path
import shutil
import subprocess

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "lib" / "fixture-env.sh"
KEYS = (
    "WORKOS_API_KEY",
    "WORKOS_CLIENT_ID",
    "WORKOS_COOKIE_PASSWORD",
    "MCP_ENCRYPTION_KEY",
    "AGENT_SECRET",
    "GAIA_BOT_API_KEY",
    "BOT_SESSION_TOKEN_SECRET",
    "BOT_LOG_HASH_SECRET",
    "BROWSER_TAKEOVER_TOKEN_SECRET",
)


def _sourced(script: Path, **preset: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in KEYS} | preset
    out = subprocess.run(
        ["bash", "-c", f'source "{script}" && env -0'],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return dict(line.split("=", 1) for line in out.split("\0") if "=" in line)


def test_a_bare_environment_gets_every_key_settings_validation_needs() -> None:
    """Regression: `mise dev --sim` without Infisical died on a missing BROWSER_TAKEOVER_TOKEN_SECRET."""
    exported = _sourced(SCRIPT)
    assert all(exported.get(key) for key in KEYS), [k for k in KEYS if not exported.get(k)]
    assert len(exported["BROWSER_TAKEOVER_TOKEN_SECRET"]) >= 32
    assert len(exported["WORKOS_COOKIE_PASSWORD"]) >= 32


def test_the_credential_key_is_one_the_api_boots_with() -> None:
    """Regression: a 28-byte key stopped every sim stack at startup, where the API checks the key it seals with."""
    assert len(urlsafe_b64decode(_sourced(SCRIPT)["MCP_ENCRYPTION_KEY"])) == 32


def test_a_key_the_caller_already_has_is_kept() -> None:
    exported = _sourced(SCRIPT, MCP_ENCRYPTION_KEY="from-infisical")
    assert exported["MCP_ENCRYPTION_KEY"] == "from-infisical"


def test_a_key_apps_api_env_defines_is_left_to_it(tmp_path: Path) -> None:
    script = tmp_path / "scripts" / "ci" / "lib" / "fixture-env.sh"
    script.parent.mkdir(parents=True)
    shutil.copy(SCRIPT, script)
    dotenv = tmp_path / "apps" / "api" / ".env"
    dotenv.parent.mkdir(parents=True)
    dotenv.write_text("MCP_ENCRYPTION_KEY=real-one-for-my-data\n# AGENT_SECRET=commented\n")

    exported = _sourced(script)

    assert "MCP_ENCRYPTION_KEY" not in exported
    assert exported["AGENT_SECRET"]

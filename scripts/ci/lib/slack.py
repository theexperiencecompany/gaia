"""slack.py — the one way a Python CI entrypoint posts to Slack: through webhook.sh, as the deploy messages do."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

WEBHOOK_SH = Path(__file__).resolve().parent / "webhook.sh"


def post(webhook: str, text: str, *, echo: bool = True) -> None:
    """Print and post the text; raise on a failed delivery. echo=False keeps it out of public logs."""
    if echo:
        print(text)
    payload = json.dumps({"text": text})
    subprocess.run(
        [
            "bash",
            "-c",
            'source "$1" && post_webhook Slack "$2" "$3"',
            "post_webhook",
            WEBHOOK_SH,
            webhook,
            payload,
        ],
        stdout=subprocess.DEVNULL,
        check=True,
    )
    print("posted to Slack")


def webhook_from_env(command: str) -> str | None:
    """Return the webhook the command posts to, or say that it is missing."""
    webhook = os.environ.get("SLACK_WEBHOOK", "")
    if webhook:
        return webhook
    print(f"::error title={command}::SLACK_WEBHOOK is not set; nothing was posted", file=sys.stderr)
    return None

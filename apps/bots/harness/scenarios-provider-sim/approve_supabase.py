"""Approve the supabase sign-in the chat just showed, as the user would in their browser.

Reads the sign-in link out of the messages the scenario runner hands it, and tells the provider
simulator to grant that session. GAIA_PROVIDER_SIM_DIR is the simulator's control directory.
"""

import html
import json
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from tests.e2e.connectors.provider_sim import KEYS, supabase_login_grant

_LOGIN_LINK = re.compile(r"https://supabase\.com/dashboard/cli/login\?[A-Za-z0-9_.~%=&@-]+")
_MARKDOWN_ESCAPE = re.compile(r"\\(.)")


def main() -> None:
    delivered: list[str] = json.loads(os.environ["GAIA_SIM_DELIVERED"])
    plain = [html.unescape(_MARKDOWN_ESCAPE.sub(r"\1", text)) for text in delivered]
    links = [match.group(0) for text in plain if (match := _LOGIN_LINK.search(text))]
    if not links:
        raise SystemExit("no supabase sign-in link was delivered in the chat")
    if "public_key=" not in links[-1]:
        raise SystemExit(f"the delivered sign-in link lost its query: {links[-1]!r}")
    directory = Path(os.environ["GAIA_PROVIDER_SIM_DIR"])
    (directory / "approved-supabase").write_text(supabase_login_grant(links[-1], KEYS["supabase"]))


main()

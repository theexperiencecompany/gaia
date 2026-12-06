"""Entry point of the browser stack's API process.

Run as python -m tests.integration.real.browser._stack.serve api <port> from
apps/api, with the stack's environment. Every setting comes from that
environment at import, as in production.
"""

from __future__ import annotations

import importlib
import sys


def main() -> None:
    """Apply the third-party patches before anything imports what they patch, as main.py and worker.py do, then serve."""
    importlib.import_module("app.patches")
    boot = importlib.import_module("tests.integration.real.browser._stack.boot")
    role = sys.argv[1]
    if role == "api":
        boot.serve_api(int(sys.argv[2]))
    else:
        raise SystemExit(f"unknown stack process {role!r}: expected api")


if __name__ == "__main__":
    main()

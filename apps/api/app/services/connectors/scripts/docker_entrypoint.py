"""A docker connector call's entrypoint: write the call's files, set its env, exec its argv.

The payload arrives on stdin, so neither the secret nor the credential files ever appear
in a host process's argv or in the container's config, which docker inspect shows.
"""

import base64
from collections.abc import Iterable, Mapping
import json
import os
from pathlib import Path
import socket
import sys
import time
from typing import TypedDict, cast
from urllib.parse import urlsplit

FILE_MODE = 0o600
DIR_MODE = 0o700
EXIT_NOT_FOUND = 127
EXIT_USAGE = 2
EXIT_NO_PROXY = 3
PROXY_ENV = "HTTPS_PROXY"
PROXY_READY_SECONDS = 15
_PROXY_POLL_SECONDS = 0.05


class PayloadFile(TypedDict):
    path: str
    # base64, so a captured binary file (a CLI's sqlite token cache) round-trips.
    content: str


class Payload(TypedDict):
    env: dict[str, str]
    files: list[PayloadFile]


def payload_file(path: str, content: bytes) -> PayloadFile:
    """Return one file as the payload carries it."""
    return PayloadFile(path=path, content=base64.b64encode(content).decode())


def encode_payload(env: Mapping[str, str], files: Iterable[PayloadFile]) -> str:
    """Encode what one call needs for the host to write to the entrypoint's stdin."""
    return json.dumps(Payload(env=dict(env), files=list(files)))


def apply_payload(raw: str) -> None:
    """Write the payload's files and put its env into this process's environment."""
    payload: Payload = cast(Payload, json.loads(raw))
    for entry in payload["files"]:
        _write_private(entry)
    os.environ.update(payload["env"])


def _write_private(entry: PayloadFile) -> None:
    path = Path(entry["path"])
    path.parent.mkdir(mode=DIR_MODE, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, FILE_MODE)
    with os.fdopen(fd, "wb") as handle:
        handle.write(base64.b64decode(entry["content"]))


def proxy_ready(proxy_url: str, deadline_seconds: float) -> bool:
    """Wait until the call's egress proxy accepts connections, its only way out."""
    parts = urlsplit(proxy_url)
    # docker_egress always sets host:port.
    address = (parts.hostname or "", parts.port or 0)  # pragma: no mutate
    deadline = time.monotonic() + deadline_seconds
    while True:
        try:
            # Bounds one attempt only.
            socket.create_connection(address, timeout=1).close()  # pragma: no mutate
            return True
        except OSError:
            if time.monotonic() >= deadline:  # pragma: no mutate — a tick either way
                return False
            time.sleep(_PROXY_POLL_SECONDS)


def main(argv: list[str]) -> int:
    """Apply the payload read from stdin, close stdin, and replace this process with argv."""
    if not argv:
        print("docker_entrypoint.py: no command to run", file=sys.stderr)
        return EXIT_USAGE
    apply_payload(sys.stdin.read())
    proxy_url = os.environ.get(PROXY_ENV)
    if proxy_url and not proxy_ready(proxy_url, PROXY_READY_SECONDS):
        print(f"docker_entrypoint.py: egress proxy {proxy_url} never came up", file=sys.stderr)
        return EXIT_NO_PROXY
    devnull = os.open(os.devnull, os.O_RDONLY)
    os.dup2(devnull, sys.stdin.fileno())
    os.close(devnull)
    try:
        os.execvp(argv[0], argv)
    except FileNotFoundError:
        print(f"{argv[0]}: command not found", file=sys.stderr)
        return EXIT_NOT_FOUND


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

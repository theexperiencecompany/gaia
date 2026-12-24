"""Send one prepared HTTPS request from inside a connector runner, for a host GAIA did not choose.

The API built and checked the request (rest_call.build_request) and hands it over as JSON in
REQUEST_ENV. This prints the body to stdout and "HTTP <status>" to stderr, and exits as
rest_call.call_rest does: 0 on 2xx, 22 on any other status, 1 when there was no response.
Standard library only: the runner has nothing of GAIA's installed. It follows no redirect.
"""

import base64
from collections.abc import Callable, Mapping
import gzip
import http.client
import json
import os
import sys
from typing import TypedDict, cast
from urllib.parse import urlsplit
import zlib

REQUEST_ENV = "GAIA_CONNECTOR_REQUEST"
# The runner's egress proxy, when it has one (docker_egress sets it).
PROXY_ENV = "HTTPS_PROXY"

EXIT_OK = 0
EXIT_NO_RESPONSE = 1
EXIT_HTTP_ERROR = 22

_DECODERS: dict[str, Callable[[bytes], bytes]] = {
    "": lambda body: body,
    "identity": lambda body: body,
    "gzip": gzip.decompress,
    "deflate": zlib.decompress,
}


class SentRequest(TypedDict):
    """rest_call.PreparedRequest as it travels, its body in base64."""

    method: str
    host: str
    port: int
    target: str
    headers: dict[str, str]
    body: str | None


def main(env: Mapping[str, str]) -> int:
    request: SentRequest = cast(SentRequest, json.loads(env[REQUEST_ENV]))
    host, port = request["host"], request["port"]
    if proxy_url := env.get(PROXY_ENV):
        proxy = urlsplit(proxy_url)
        # GAIA sets the proxy itself, so it always names a host.
        proxy_host = proxy.hostname or ""  # pragma: no mutate
        connection = http.client.HTTPSConnection(proxy_host, proxy.port)
        connection.set_tunnel(host, port)
    else:
        connection = http.client.HTTPSConnection(host, port)
    body = None if request["body"] is None else base64.b64decode(request["body"])
    try:
        connection.request(request["method"], request["target"], body, request["headers"])
        response = connection.getresponse()
        encoding = response.headers.get("Content-Encoding", "").lower()
        if (decode := _DECODERS.get(encoding)) is None:
            raise http.client.HTTPException(
                f"the reply is {encoding}-encoded, which GAIA cannot read"
            )
        reply = response.read()
        reply = decode(reply) if reply else reply
    except (OSError, EOFError, zlib.error, http.client.HTTPException) as error:
        print(f"request failed: {error}", file=sys.stderr)
        return EXIT_NO_RESPONSE
    finally:
        connection.close()
    sys.stdout.buffer.write(reply)
    sys.stdout.flush()
    print(f"HTTP {response.status}", file=sys.stderr)
    return EXIT_OK if 200 <= response.status < 300 else EXIT_HTTP_ERROR


if __name__ == "__main__":
    sys.exit(main(os.environ))

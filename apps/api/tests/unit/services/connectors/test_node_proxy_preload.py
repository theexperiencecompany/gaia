"""The Node preload every connector call runs: axios's proxied requests become CONNECT tunnels."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from app.services.connectors import scripts

_PRELOAD = Path(scripts.__file__).with_name("node_proxy.cjs")

_AXIOS_THROUGH_PROXY = """
const http = require("node:http");
const seen = [];
const proxy = http.createServer((req) => seen.push(`forward ${req.url}`));
proxy.on("connect", (req, socket) => {
  seen.push(`connect ${req.url}`);
  socket.destroy();
});
proxy.listen(0, "127.0.0.1", () => {
  const port = proxy.address().port;
  const url = `http://127.0.0.1:${port}`;
  http.setGlobalProxyFromEnv({ HTTPS_PROXY: url, HTTP_PROXY: url });
  if (process.argv[1]) require(process.argv[1]);
  // What axios hands http.request for an https URL when HTTPS_PROXY is set.
  try {
    const request = http.request({ hostname: "127.0.0.1", port, path: "https://example.test/x",
      headers: { host: "example.test" } });
    request.on("error", (error) => seen.push(error.message));
    request.end();
  } catch (error) {
    seen.push(error.message);
  }
  setTimeout(() => { console.log(JSON.stringify(seen)); process.exit(); }, 500);
});
"""

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


def _axios_through_proxy(*node_args: str) -> list[str]:
    ran = subprocess.run(
        ["node", "-e", _AXIOS_THROUGH_PROXY, *node_args],
        env={**os.environ, "NO_PROXY": "", "no_proxy": "", "NODE_OPTIONS": ""},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    seen: list[str] = json.loads(ran.stdout)
    return seen


def test_an_axios_proxied_request_becomes_a_connect_tunnel() -> None:
    assert _axios_through_proxy(str(_PRELOAD))[0] == "connect example.test:443"


def test_without_the_preload_node_rejects_an_axios_proxied_request() -> None:
    (error,) = _axios_through_proxy()

    assert "must match the request authority" in error

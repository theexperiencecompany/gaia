"""The Node preload every connector call runs: axios's proxied requests become CONNECT tunnels."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from app.services.connectors import scripts

_PRELOAD = Path(scripts.__file__).with_name("node_proxy.cjs")

_REPO = Path(__file__).resolve().parents[6]
_AXIOS_DIR = _REPO / "libs" / "shared" / "ts"

_AXIOS_THROUGH_PROXY = """
const http = require("node:http");
const https = require("node:https");
const seen = [];
const proxy = http.createServer((req) => seen.push(`forward ${req.url}`));
proxy.on("connect", (req, socket) => {
  seen.push(`connect ${req.url}`);
  socket.destroy();
});
proxy.listen(0, "127.0.0.1", async () => {
  const url = `http://127.0.0.1:${proxy.address().port}`;
  process.env.HTTPS_PROXY = url;
  http.setGlobalProxyFromEnv({ HTTPS_PROXY: url, HTTP_PROXY: url });
  const [preload, axiosDir, agentKind] = process.argv.slice(1);
  if (preload) require(preload);
  if (agentKind.startsWith("forwarded")) {
    // What an older axios hands http.request for an https URL; the lockfile's axios tunnels itself.
    const options = { hostname: "127.0.0.1", port: proxy.address().port,
      path: "https://example.test/x", headers: { host: "example.test" } };
    if (agentKind === "forwarded-with-http-agent") options.agent = new http.Agent();
    try {
      const request = http.request(options);
      request.on("error", (error) => seen.push(error.message));
      request.end();
    } catch (error) {
      seen.push(error.message);
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
    console.log(JSON.stringify(seen));
    process.exit();
  }
  const axios = require(require.resolve("axios", { paths: [axiosDir] }));
  const config = { signal: AbortSignal.timeout(3000) };
  if (agentKind === "http") config.httpAgent = new http.Agent();
  try {
    await axios.get("https://example.test/x", config);
  } catch (error) {
    if (seen.length === 0) seen.push(error.message);
  }
  console.log(JSON.stringify(seen));
  process.exit();
});
"""

pytestmark = [
    pytest.mark.skipif(shutil.which("node") is None, reason="needs node"),
    pytest.mark.skipif(
        not (_AXIOS_DIR / "node_modules" / "axios").is_dir(),
        reason="needs the pnpm install that provides axios",
    ),
]


def _axios_through_proxy(preload: Path | None, agent: str = "") -> list[str]:
    ran = subprocess.run(
        ["node", "-e", _AXIOS_THROUGH_PROXY, str(preload or ""), str(_AXIOS_DIR), agent],
        env={**os.environ, "NO_PROXY": "", "no_proxy": "", "NODE_OPTIONS": ""},
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    seen: list[str] = json.loads(ran.stdout)
    return seen


@pytest.mark.parametrize("agent", ["", "http"])
def test_an_axios_proxied_request_becomes_a_connect_tunnel(agent: str) -> None:
    assert _axios_through_proxy(_PRELOAD, agent)[0] == "connect example.test:443"


def test_a_forwarded_request_becomes_a_connect_tunnel() -> None:
    assert _axios_through_proxy(_PRELOAD, "forwarded")[0] == "connect example.test:443"


def test_a_forwarded_request_with_an_http_agent_becomes_a_connect_tunnel() -> None:
    assert (
        _axios_through_proxy(_PRELOAD, "forwarded-with-http-agent")[0] == "connect example.test:443"
    )


def test_without_the_preload_node_rejects_a_forwarded_request() -> None:
    (error,) = _axios_through_proxy(None, "forwarded")

    assert "must match the request authority" in error

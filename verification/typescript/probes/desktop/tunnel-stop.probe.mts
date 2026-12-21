// Probe (shared_bridge.stop_kills_children, exited_server_fails_fast, removed_server_not_reregistered):
// Tunnel.stop() closes the sessions it holds. A session
// whose child is still being spawned is not in the map yet, so stop() could miss it; this stops the
// tunnel at ten delays after the cloud's mcp.open and counts the children left. Real Tunnel
// (bridge-core) against a local stand-in for GAIA's /device/token and /ws/device; mcp.open names a
// stdio server whose command is a `sleep`. Run from verification/typescript:
//   node --import tsx ./probes/desktop/tunnel-stop.probe.mts
import { execSync } from "node:child_process";
import { createServer } from "node:http";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";

const tunnelFile = new URL("../../../../libs/shared/ts/src/bridge-core/tunnel.ts", import.meta.url);
const { WebSocketServer } = createRequire(tunnelFile)("ws");
const { configureBridge, Tunnel } = await import("../../../../libs/shared/ts/src/bridge-core/index.ts");

const MARKER = "sleep 987654";
const stateDir = mkdtempSync(join(tmpdir(), "gaia-tunnel-repro-"));
mkdirSync(stateDir, { recursive: true });
writeFileSync(join(stateDir, "config.json"), JSON.stringify({ servers: [{ type: "stdio", key: "k1", name: "k1", command: "sleep", args: ["987654"], env: {} }] }));
const credentials = (apiUrl: string) => JSON.stringify({ apiUrl, deviceId: "d1", refreshToken: "rt" });
configureBridge({ stateDir, env: process.env, shell: "/bin/sh", logger: { info: () => undefined, error: () => undefined } });

const http = createServer((req, res) => {
  res.writeHead(200, { "content-type": "application/json" });
  res.end(JSON.stringify({ access_token: "access", refresh_token: "rt-next" }));
});
const wss = new WebSocketServer({ server: http, path: "/api/v1/ws/device" });
/** Frames the tunnel sent up to the cloud, as {t, ...}. */
const upFrames: { t: string; error?: string }[] = [];
let cloud: { send: (data: string) => void } | null = null;
wss.on("connection", (socket: { send: (data: string) => void; on: (event: string, listener: (raw: Buffer) => void) => void }) => {
  cloud = socket;
  socket.on("message", (raw) => upFrames.push(JSON.parse(raw.toString())));
});
await new Promise<void>((resolve) => http.listen(0, "127.0.0.1", resolve));
const apiUrl = `http://127.0.0.1:${(http.address() as AddressInfo).port}`;
writeFileSync(join(stateDir, "credentials.json"), credentials(apiUrl));

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const children = () => Number(execSync(`pgrep -f '${MARKER}' | wc -l`).toString().trim());
const reap = () => execSync(`pkill -f '${MARKER}' || true`);

const open = async () => {
  reap();
  cloud = null;
  const tunnel = new Tunnel({ apiUrl, deviceId: "d1", refreshToken: "rt" });
  void tunnel.run();
  for (let waited = 0; !cloud && waited < 5000; waited += 5) await wait(5);
  if (!cloud) throw new Error("the tunnel never connected");
  await wait(30);
  (cloud as { send: (data: string) => void }).send(JSON.stringify({ t: "mcp.open", sid: "s1", server: "k1", pod: "p" }));
  return tunnel;
};
let failed = 0;
{
  const tunnel = await open();
  await wait(500);
  console.log(`control: ${children()} child process(es) running while the session is open`);
  await tunnel.stop();
  await wait(500);
  console.log(`control: ${children()} child process(es) running after stop()`);
}

{
  const tunnel = await open();
  await wait(500);
  upFrames.length = 0;
  reap();
  await wait(500);
  const told = upFrames.find((frame) => frame.t === "mcp.error");
  if (!told) failed += 1;
  console.log(`${told ? "ok   " : "WRONG"} exited server: the cloud was told ${told ? `"${told.error}"` : "nothing"} after the child exited on its own`);
  await tunnel.stop();
}
{
  const tunnel = await open();
  await wait(300);
  (cloud as { send: (data: string) => void } | null)?.send(JSON.stringify({ t: "server.remove", key: "k1" }));
  await wait(300);
  const left = JSON.parse(readFileSync(join(stateDir, "config.json"), "utf-8")).servers.length;
  if (left !== 0) failed += 1;
  console.log(`${left === 0 ? "ok   " : "WRONG"} removed server: ${left} server(s) left in the local config after the cloud's server.remove`);
  await tunnel.stop();
  writeFileSync(join(stateDir, "config.json"), JSON.stringify({ servers: [{ type: "stdio", key: "k1", name: "k1", command: "sleep", args: ["987654"], env: {} }] }));
}

let orphaned = 0;
const DELAYS_MS = [0, 1, 2, 4, 8, 16, 32, 64, 150, 400];
for (const delay of DELAYS_MS) {
  const tunnel = await open();
  await wait(delay);
  await tunnel.stop();
  await wait(700);
  const left = children();
  if (left > 0) orphaned += 1;
  console.log(`stop() ${String(delay).padStart(3)} ms after mcp.open: ${left} child process(es) still running after stop()`);
  reap();
}
console.log(orphaned > 0 || failed > 0 ? `${orphaned} of ${DELAYS_MS.length} stops left a local child running; ${failed} other check(s) failed` : `HOLDS: no child survived any of the ${DELAYS_MS.length} stop timings`);
http.close();
process.exit(0);

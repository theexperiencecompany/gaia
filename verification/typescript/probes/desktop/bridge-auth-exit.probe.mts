// Probe (shared_bridge.revoked_device_stops, desktop.auth_exit_no_reconnect_loop): the real
// BridgeHost and Tunnel against a local stand-in for GAIA's /device/token. A 401 (revoked device)
// must end in one request and an unpaired device; a 503 must keep the credential and be retried.
// Run from verification/typescript:
//   node --import tsx --import ./loader/register.mjs ./probes/desktop/bridge-auth-exit.probe.mts
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const userData = mkdtempSync(join(tmpdir(), "gaia-bridge-probe-"));
process.env["GAIA_SHIM_USER_DATA"] = userData;
const { BridgeHost } = await import("../../../../apps/desktop/src/main/bridge/host.ts");

let tokenRequests = 0;
let answer = { status: 401, body: { code: "device_revoked", message: "this device was revoked" } };
const api = createServer((req, res) => {
  if (req.method === "POST" && req.url === "/api/v1/device/token") tokenRequests += 1;
  res.writeHead(answer.status, { "content-type": "application/json" });
  res.end(JSON.stringify(answer.body));
});
await new Promise<void>((resolve) => api.listen(0, "127.0.0.1", resolve));
const apiUrl = `http://127.0.0.1:${(api.address() as AddressInfo).port}`;

const credentialsPath = join(userData, "bridge", "credentials.json");
const pair = () => {
  mkdirSync(join(userData, "bridge"), { recursive: true });
  writeFileSync(credentialsPath, JSON.stringify({ apiUrl, deviceId: "d1", refreshToken: "rt", userId: "u1" }));
};
const paired = () => Boolean(JSON.parse(readFileSync(credentialsPath, "utf-8")).refreshToken);
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

let wrong = 0;
const check = (what: string, ok: boolean, detail: string) => {
  if (!ok) wrong += 1;
  console.log(`${ok ? "ok   " : "WRONG"} ${what}: ${detail}`);
};

for (const [name, status, body] of [
  ["401 from /device/token (revoked)", 401, { code: "device_revoked", message: "this device was revoked" }],
  ["503 from /device/token (API down)", 503, { code: "unavailable", message: "try later" }],
] as const) {
  answer = { status, body };
  tokenRequests = 0;
  pair();
  const host = new BridgeHost();
  await host.start();
  await wait(1500);
  const early = tokenRequests;
  await wait(3000);
  const status_ = host.status();
  const detail = `${early} request(s) by 1.5 s, ${tokenRequests} by 4.5 s, paired=${paired()}, running=${status_.running}`;
  if (status === 401) check(name, tokenRequests === early && !paired() && !status_.running, detail);
  else check(name, tokenRequests > early && paired() && status_.running, detail);
  await host.stop();
}
console.log(wrong === 0 ? "HOLDS" : `${wrong} probe(s) answered wrongly`);
api.close();
process.exit(0);

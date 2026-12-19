// Probe (desktop.added_server_settles): the real BridgeHost.addServer with a command that does not
// exist and one that starts but never speaks MCP. Each must show "connecting" at once and settle
// to "error" on its own. Run from verification/typescript:
//   node --import tsx --import ./loader/register.mjs ./probes/desktop/added-server-settles.probe.mts
import { execSync } from "node:child_process";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const userData = mkdtempSync(join(tmpdir(), "gaia-added-server-probe-"));
process.env["GAIA_SHIM_USER_DATA"] = userData;
// A plain shell, so the login-shell PATH the host captures is this process's own.
process.env["SHELL"] = "/bin/sh";
mkdirSync(join(userData, "bridge"), { recursive: true });
writeFileSync(join(userData, "bridge", "credentials.json"), JSON.stringify({ apiUrl: "http://127.0.0.1:1", deviceId: "d1", refreshToken: "rt", userId: "u1" }));
const { BridgeHost } = await import("../../../../apps/desktop/src/main/bridge/host.ts");

const host = new BridgeHost();
const viewOf = (key: string) => host.listServers().find((server) => server.key === key);
const stateOf = (key: string) => viewOf(key)?.state;
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const SERVERS = [
  { key: "missing", command: "gaia-probe-no-such-command", args: [] as string[] },
  { key: "silent", command: "sleep", args: ["987655"] },
];
for (const { key, command, args } of SERVERS) {
  await host.addServer({ type: "stdio", key, name: key, command, args, env: {} });
  console.log(`${key}: right after addServer -> ${stateOf(key)}`);
}
const startedAt = Date.now();
const settledAt: Record<string, number> = {};
while (Date.now() - startedAt < 90_000 && Object.keys(settledAt).length < SERVERS.length) {
  await wait(250);
  for (const { key } of SERVERS) {
    if (settledAt[key] === undefined && stateOf(key) !== "connecting") settledAt[key] = Date.now() - startedAt;
  }
}
let wrong = 0;
for (const { key } of SERVERS) {
  const ok = stateOf(key) === "error" && settledAt[key] !== undefined;
  if (!ok) wrong += 1;
  console.log(`${ok ? "ok   " : "WRONG"} ${key}: ${stateOf(key)} after ${settledAt[key] ?? "more than 90000"} ms (${viewOf(key)?.error ?? "no error text"})`);
}
console.log(wrong === 0 ? "HOLDS" : `${wrong} server(s) did not settle to error`);
execSync("pkill -f 'sleep 987655' || true");
process.exit(0);

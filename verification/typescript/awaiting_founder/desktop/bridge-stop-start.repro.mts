// Repro (desktop.intentional_stop_not_auth_exit): Stop then Start of the bridge, while the stopped
// tunnel is still waiting out a reconnect backoff, unpairs the device: the old supervise loop sees
// the new start's intentionalStop=false and takes its own return for an auth exit. Real BridgeHost
// and Tunnel (bridge-core); electron is the verification stand-in; the API is an address that
// refuses connections, so the tunnel is in its reconnect backoff. Run from verification/typescript:
//   node --import tsx --import ./loader/register.mjs ./awaiting_founder/desktop/bridge-stop-start.repro.mts
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const userData = mkdtempSync(join(tmpdir(), "gaia-bridge-repro-"));
process.env["GAIA_SHIM_USER_DATA"] = userData;
const { BridgeHost } = await import("../../../../apps/desktop/src/main/bridge/host.ts");

const credentialsPath = join(userData, "bridge", "credentials.json");
const pair = () => {
  mkdirSync(join(userData, "bridge"), { recursive: true });
  writeFileSync(
    credentialsPath,
    JSON.stringify({ apiUrl: "http://127.0.0.1:1", deviceId: "d1", refreshToken: "rt", userId: "u1" }),
  );
};
const isPaired = () => Boolean(JSON.parse(readFileSync(credentialsPath, "utf-8")).refreshToken);
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

// Controls: a bridge left running, and one stopped and left stopped, both keep the device paired.
for (const [name, steps] of [
  ["left running", async (_host: InstanceType<typeof BridgeHost>) => undefined],
  ["stopped, not restarted", async (host: InstanceType<typeof BridgeHost>) => host.stop()],
] as const) {
  pair();
  const host = new BridgeHost();
  await host.start();
  await wait(150);
  await steps(host);
  await wait(1500);
  console.log(`control (${name}): device ${isPaired() ? "still paired" : "UNPAIRED"}`);
  await host.stop();
}

const TRIALS = 10;
let unpaired = 0;
for (let trial = 1; trial <= TRIALS; trial += 1) {
  pair();
  const host = new BridgeHost();
  await host.start();
  await wait(150);
  await host.stop();
  await host.start();
  await wait(1500);
  const paired = isPaired();
  if (!paired) unpaired += 1;
  console.log(`trial ${trial}: stopped and restarted the bridge; device ${paired ? "still paired" : "UNPAIRED (credentials cleared)"}`);
  await host.stop();
}
console.log(`${unpaired} of ${TRIALS} Stop-then-Start sequences unpaired the device`);
console.log(unpaired > 0 ? "REPRODUCED: stopping the bridge then starting it again cleared the device credential" : "not reproduced");
process.exit(0);

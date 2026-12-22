/**
 * Stopping the device bridge and starting it again keeps the device paired. The stopped tunnel is
 * still waiting to reconnect when the new one starts, and its return used to read as a refusal.
 * Real host and tunnel, with an API address that refuses connections.
 */

import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const { paths } = vi.hoisted(() => ({ paths: { userData: "" } }));
// The tunnel's random wait before a reconnect, fixed so a stop always lands inside one.
const RECONNECT_WAIT_MS = 300;
vi.mock("node:crypto", async (importOriginal) => ({
  ...(await importOriginal<typeof import("node:crypto")>()),
  randomInt: () => 300,
}));
vi.mock("electron", () => ({
  app: { getPath: () => paths.userData, getVersion: () => "0.0.0" },
  session: {
    defaultSession: {
      fetch: async () => Response.json({ user_id: "u1" }),
      cookies: { get: async () => [{ name: "wos_session", value: "s" }] },
    },
  },
}));

import { BridgeHost } from "../src/main/bridge/host";

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

beforeEach(() => {
  paths.userData = mkdtempSync(join(tmpdir(), "gaia-bridge-"));
  mkdirSync(join(paths.userData, "bridge"));
  writeFileSync(
    join(paths.userData, "bridge", "credentials.json"),
    JSON.stringify({
      apiUrl: "http://127.0.0.1:1",
      deviceId: "d1",
      refreshToken: "rt",
      userId: "u1",
    }),
  );
  vi.spyOn(console, "log").mockImplementation(() => undefined);
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  rmSync(paths.userData, { recursive: true, force: true });
});

it("keeps the device paired and the new tunnel running", async () => {
  const host = new BridgeHost();
  await host.start();
  await wait(RECONNECT_WAIT_MS / 2);

  await host.stop();
  expect(host.status()).toMatchObject({ paired: true, running: false });
  await host.start();
  // The stopped tunnel has woken and returned by now.
  await wait(RECONNECT_WAIT_MS * 2);

  expect(host.status()).toMatchObject({ paired: true, running: true });
  await host.stop();
});

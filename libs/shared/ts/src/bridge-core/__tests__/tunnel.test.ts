// A socket that dies without a close (network switch, laptop sleep) must not
// leave the device offline forever: the tunnel redials when GAIA goes silent.

import { mkdtempSync, rmSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { WebSocketServer } from "ws";
import { configureBridge } from "../env.js";
import { Tunnel } from "../tunnel.js";

const server = new WebSocketServer({ port: 0 });
const apiUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;

vi.mock("../rotation-lock.js", () => ({
  rotateCredentials: vi.fn(async () => ({
    creds: { apiUrl },
    accessToken: "access-token",
  })),
}));
vi.mock("../constants.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../constants.js")>()),
  SERVER_SILENCE_TIMEOUT_MS: 300,
  SILENCE_CHECK_INTERVAL_MS: 50,
  RECONNECT_SPREAD_MS: 10,
}));

const stateDir = mkdtempSync(join(tmpdir(), "gaia-tunnel-test-"));
configureBridge({ stateDir });

afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
  rmSync(stateDir, { recursive: true, force: true });
});

async function connectionsWithin(ms: number, pingEveryMs?: number) {
  let connections = 0;
  const pingers: NodeJS.Timeout[] = [];
  server.removeAllListeners("connection");
  server.on("connection", (socket) => {
    connections += 1;
    if (pingEveryMs) {
      pingers.push(
        setInterval(
          () => socket.send(JSON.stringify({ t: "ping" })),
          pingEveryMs,
        ),
      );
    }
  });
  const tunnel = new Tunnel({
    apiUrl,
    deviceId: "device-1",
    refreshToken: "refresh-token",
  });
  const running = tunnel.run();
  await new Promise((r) => setTimeout(r, ms));
  await tunnel.stop();
  for (const p of pingers) clearInterval(p);
  for (const socket of server.clients) socket.terminate();
  await running;
  return connections;
}

describe("Tunnel", () => {
  afterEach(() => server.removeAllListeners("connection"));

  it("redials when the server goes silent without closing", async () => {
    expect(await connectionsWithin(1_000)).toBeGreaterThanOrEqual(2);
  });

  it("keeps one connection while the server keeps pinging", async () => {
    expect(await connectionsWithin(1_000, 50)).toBe(1);
  });
});

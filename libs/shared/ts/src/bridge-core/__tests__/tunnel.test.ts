// A socket that dies without a close (network switch, laptop sleep) must not
// leave the device offline forever: the tunnel redials when GAIA goes silent.

import { mkdtempSync, rmSync } from "node:fs";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  afterAll,
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import { type WebSocket, WebSocketServer } from "ws";
import {
  SERVER_SILENCE_TIMEOUT_MS,
  SILENCE_CHECK_INTERVAL_MS,
} from "../constants.js";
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

interface Connection {
  socket: WebSocket;
  /** Frames the tunnel has sent on it: a hello, then a pong for each ping. */
  frames: number;
}

/** The clock the tunnel judges silence by. Only the test moves it, so a slow machine never looks silent. */
let now = 0;

function dial() {
  const connections: Connection[] = [];
  server.on("connection", (socket) => {
    const connection = { socket, frames: 0 };
    connections.push(connection);
    socket.on("message", () => {
      connection.frames += 1;
    });
  });
  const tunnel = new Tunnel({
    apiUrl,
    deviceId: "device-1",
    refreshToken: "refresh-token",
  });
  const running = tunnel.run();
  return {
    connections,
    async hangUp() {
      await tunnel.stop();
      for (const socket of server.clients) socket.terminate();
      await running;
    },
  };
}

const until = (check: () => void) => vi.waitFor(check, { timeout: 4_000 });

describe("Tunnel", () => {
  beforeEach(() => {
    now = 1_000_000;
    vi.spyOn(Date, "now").mockImplementation(() => now);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    server.removeAllListeners("connection");
  });

  it("redials when the server goes silent without closing", async () => {
    const { connections, hangUp } = dial();
    await until(() => expect(connections[0]?.frames).toBe(1));

    now += SERVER_SILENCE_TIMEOUT_MS + 1;

    await until(() => expect(connections).toHaveLength(2));
    await hangUp();
  });

  it("keeps one connection while the server keeps pinging", async () => {
    const { connections, hangUp } = dial();
    await until(() => expect(connections[0]?.frames).toBe(1));

    for (const pongs of [1, 2, 3]) {
      now += SERVER_SILENCE_TIMEOUT_MS - 1;
      connections[0].socket.send(JSON.stringify({ t: "ping" }));
      await until(() => expect(connections[0].frames).toBe(1 + pongs));
    }
    await new Promise((r) => setTimeout(r, 4 * SILENCE_CHECK_INTERVAL_MS));

    expect(connections).toHaveLength(1);
    await hangUp();
  });
});

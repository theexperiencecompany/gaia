// Registering configured servers: a device with no local MCP servers still
// comes online, because commands and files need no server.

import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

const rotateCredentials = vi.fn(async () => ({
  creds: { apiUrl: "https://api.example.test" },
  accessToken: "access-token",
}));
const registerServer = vi.fn(async () => undefined);

vi.mock("../rotation-lock.js", () => ({ rotateCredentials }));
vi.mock("../api.js", () => ({
  registerServer,
  deregisterServer: vi.fn(),
}));

const stateDirs: string[] = [];

async function freshModules() {
  vi.resetModules();
  const env = await import("../env.js");
  const config = await import("../config.js");
  const register = await import("../register.js");
  const stateDir = mkdtempSync(join(tmpdir(), "gaia-register-test-"));
  stateDirs.push(stateDir);
  env.configureBridge({ stateDir });
  return { ...config, ...register };
}

describe("registerConfiguredServers", () => {
  afterEach(() => {
    rotateCredentials.mockClear();
    registerServer.mockClear();
    for (const dir of stateDirs.splice(0)) {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  it("succeeds with no servers and still proves the pairing", async () => {
    const { registerConfiguredServers } = await freshModules();
    await expect(registerConfiguredServers()).resolves.toBeUndefined();
    expect(rotateCredentials).toHaveBeenCalledTimes(1);
    expect(registerServer).not.toHaveBeenCalled();
  });

  it("registers every configured server", async () => {
    const { upsertServer, registerConfiguredServers } = await freshModules();
    upsertServer({
      key: "notes",
      name: "Notes",
      type: "stdio",
      command: "notes-mcp",
      args: [],
      env: {},
    });
    await registerConfiguredServers();
    expect(registerServer).toHaveBeenCalledWith(
      "https://api.example.test",
      "access-token",
      "notes",
      "Notes",
      "stdio",
    );
  });
});

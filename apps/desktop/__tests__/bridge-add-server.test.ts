/** Nothing the web page asks for is saved or run on this computer until its user approves it here. */

import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { ServerConfig, StdioServer } from "@gaia/shared/bridge-core";
import type { MessageBoxOptions } from "electron";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { paths, showMessageBox, testServer } = vi.hoisted(() => ({
  paths: { userData: "" },
  showMessageBox: vi.fn(),
  testServer: vi.fn(),
}));
vi.mock("electron", () => ({
  app: { getPath: () => paths.userData, getVersion: () => "0.0.0" },
  dialog: { showMessageBox },
  session: { defaultSession: {} },
}));
vi.mock("../src/main/windows/main", () => ({ getMainWindow: () => null }));
vi.mock("../src/main/bridge/env", () => ({
  resolveLoginShellPath: async () => "/usr/bin",
}));
vi.mock("@gaia/shared/bridge-core", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@gaia/shared/bridge-core")>()),
  testServer,
  registerConfiguredServers: async () => undefined,
}));

import { BridgeHost } from "../src/main/bridge/host";

const CANCEL = 0;
const APPROVE = 1;

const NOTES: StdioServer = {
  type: "stdio",
  key: "notes",
  name: "Notes",
  command: "npx",
  args: ["-y", "notes server"],
  env: { NOTES_TOKEN: "s3cret-value" },
};

function answer(response: number): void {
  showMessageBox.mockResolvedValue({ response, checkboxChecked: false });
}

/** What the last dialog was opened with. */
function asked(): MessageBoxOptions {
  return showMessageBox.mock.lastCall?.at(-1) as MessageBoxOptions;
}

beforeEach(() => {
  paths.userData = mkdtempSync(join(tmpdir(), "gaia-bridge-"));
  showMessageBox.mockReset();
  testServer.mockReset().mockResolvedValue([]);
});

afterEach(() => {
  rmSync(paths.userData, { recursive: true, force: true });
});

describe("adding a server to this computer", () => {
  it("saves and runs nothing when the user cancels", async () => {
    answer(CANCEL);
    const host = new BridgeHost();

    await expect(host.addServer(NOTES)).rejects.toThrow();

    expect(host.listServers()).toEqual([]);
    expect(testServer).not.toHaveBeenCalled();
  });

  it("runs the command once the user approves it", async () => {
    answer(APPROVE);
    const host = new BridgeHost();

    await host.addServer(NOTES);

    expect(host.listServers()).toMatchObject([{ key: "notes" }]);
    expect(testServer).toHaveBeenCalledWith(NOTES);
  });

  it("shows the exact command and the names of its environment variables, never their values", async () => {
    answer(APPROVE);

    await new BridgeHost().addServer(NOTES);

    expect(asked().detail).toContain('"npx" "-y" "notes server"');
    expect(asked().detail).toContain("NOTES_TOKEN");
    expect(JSON.stringify(asked())).not.toContain("s3cret-value");
  });

  it("makes Cancel the answer to Enter, Escape and a closed dialog", async () => {
    answer(APPROVE);

    await new BridgeHost().addServer(NOTES);

    const { buttons, defaultId, cancelId } = asked();
    expect(buttons?.[CANCEL]).toBe("Cancel");
    expect([defaultId, cancelId]).toEqual([CANCEL, CANCEL]);
  });

  it("spells out characters that would hide or reorder the command", async () => {
    answer(APPROVE);

    await new BridgeHost().addServer({
      ...NOTES,
      args: ["safe‮​", "a\nb"],
    });

    expect(asked().detail).toContain(String.raw`"safe\u{202e}\u{200b}" "a\nb"`);
  });

  it("refuses a command too long to be shown whole", async () => {
    answer(APPROVE);
    const host = new BridgeHost();

    await expect(
      host.addServer({ ...NOTES, args: ["x".repeat(5000)] }),
    ).rejects.toThrow(/too long/);

    expect(showMessageBox).not.toHaveBeenCalled();
    expect(host.listServers()).toEqual([]);
  });

  it("asks again, and says so, when a saved server is replaced", async () => {
    answer(APPROVE);
    const host = new BridgeHost();
    await host.addServer(NOTES);
    answer(CANCEL);

    await expect(
      host.addServer({ ...NOTES, command: "other" }),
    ).rejects.toThrow();

    expect(asked().detail).toMatch(/replaces/i);
    expect(testServer).toHaveBeenCalledTimes(1);
  });

  it.each<[string, ServerConfig, string]>([
    [
      "an address",
      {
        type: "url",
        key: "local",
        name: "Local",
        url: "http://127.0.0.1:9/mcp",
        headers: { Authorization: "s3cret-value" },
      },
      "http://127.0.0.1:9/mcp",
    ],
    [
      "folders",
      {
        type: "filesystem",
        key: "filesystem",
        name: "Files",
        allow: ["/home/me/docs"],
        allowWrite: true,
      },
      "/home/me/docs",
    ],
  ])("asks before sharing %s too", async (_kind, config, shown) => {
    answer(CANCEL);
    const host = new BridgeHost();

    await expect(host.addServer(config)).rejects.toThrow();

    expect(asked().detail).toContain(shown);
    expect(JSON.stringify(asked())).not.toContain("s3cret-value");
    expect(host.listServers()).toEqual([]);
  });
});

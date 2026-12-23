/**
 * What the main process refuses: a `gaia://` sign-in it did not start, and update calls from a
 * frame outside the app. Only electron is stood in for.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";

const { handlers, cookiesSet } = vi.hoisted(() => ({
  handlers: new Map<string, (event: unknown) => unknown>(),
  cookiesSet: vi.fn(async () => undefined),
}));
vi.mock("electron", () => ({
  app: { isPackaged: false, getPath: () => "/nonexistent" },
  BrowserWindow: { getAllWindows: () => [] },
  ipcMain: {
    handle: (channel: string, handler: (event: unknown) => unknown) =>
      handlers.set(channel, handler),
  },
  session: { defaultSession: { cookies: { set: cookiesSet } } },
  screen: {},
  shell: {},
}));
vi.mock("electron-updater", () => ({ default: { autoUpdater: {} } }));

import type { BrowserWindow } from "electron";
import { IPC } from "../src/ipc-channels";
import { handleDeepLink } from "../src/main/deep-link";
import { getAppOrigin } from "../src/main/server-config";
import { startSignIn } from "../src/main/sign-in-nonce";
import { setupUpdater } from "../src/main/updater";

const SIGN_IN = "https://api.heygaia.io/api/v1/oauth/login/workos/desktop";

const nonceOf = (link: string) => new URL(link).searchParams.get("nonce");

async function openCallback(query: string): Promise<string[]> {
  vi.useFakeTimers();
  const loaded: string[] = [];
  const window = {
    isDestroyed: () => false,
    loadURL: (url: string) => loaded.push(url),
    webContents: { send: () => undefined },
  } as unknown as BrowserWindow;
  const handled = handleDeepLink(`gaia://auth/callback?${query}`, window);
  await vi.runAllTimersAsync();
  await handled;
  vi.useRealTimers();
  return loaded;
}

describe("a gaia:// sign-in", () => {
  beforeEach(() => {
    cookiesSet.mockClear();
    vi.spyOn(console, "log").mockImplementation(() => undefined);
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
  });

  it.each(["token=THEIRS", "token=THEIRS&nonce=guess", "token=THEIRS&nonce="])(
    "is ignored when this app did not start it (%s)",
    async (query) => {
      startSignIn(SIGN_IN);

      expect(await openCallback(query)).toEqual([]);
      expect(cookiesSet).not.toHaveBeenCalled();
    },
  );

  it("signs in once with the nonce of either tab the user opened", async () => {
    const first = nonceOf(startSignIn(SIGN_IN));
    const second = nonceOf(startSignIn(SIGN_IN));

    expect(await openCallback(`token=MINE&nonce=${first}`)).toEqual([
      `${getAppOrigin()}/c`,
    ]);
    expect(cookiesSet).toHaveBeenCalledWith(
      expect.objectContaining({ value: "MINE" }),
    );
    expect(await openCallback(`token=AGAIN&nonce=${first}`)).toEqual([]);
    expect(await openCallback(`token=AGAIN&nonce=${second}`)).toEqual([]);
    expect(cookiesSet).toHaveBeenCalledTimes(1);
  });

  it.each(["https://heygaia.io/pricing?a=1", "https://"])(
    "leaves any other link as it is (%s)",
    (link) => {
      expect(startSignIn(link)).toBe(link);
    },
  );
});

describe("the update calls", () => {
  const from = (origin: string) => ({ senderFrame: { origin } });

  it.each([IPC.updateGetState, IPC.updateRestart])(
    "%s refuses a frame outside the app",
    (channel) => {
      setupUpdater();
      expect(() =>
        handlers.get(channel)?.(from("https://evil.example")),
      ).toThrow("Untrusted IPC sender");
    },
  );

  it("still answer the app itself", () => {
    setupUpdater();
    const event = from(getAppOrigin());
    expect(handlers.get(IPC.updateGetState)?.(event)).toEqual({
      readyVersion: null,
      installing: false,
    });
    expect(() => handlers.get(IPC.updateRestart)?.(event)).toThrow(
      "No update is ready to install",
    );
  });
});

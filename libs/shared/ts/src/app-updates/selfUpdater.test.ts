import { beforeEach, describe, expect, it, vi } from "vitest";
import { createSelfUpdater, LOOK_AGAIN_AFTER_MS } from "./selfUpdater";

function phone() {
  let remembered: string | null = null;
  let now = 1_000_000;
  const ports = {
    check: vi.fn(async () => true),
    fetch: vi.fn(async () => undefined),
    reload: vi.fn(async () => undefined),
    mayReload: vi.fn(() => true),
    lastReload: {
      read: vi.fn(() => remembered),
      write: vi.fn((version: string) => {
        remembered = version;
      }),
    },
    now: () => now,
    onError: vi.fn(),
  };
  return {
    ports,
    updater: createSelfUpdater(ports),
    /** What a reload does to this code: a new start that remembers only what was stored. */
    restart: () => createSelfUpdater(ports),
    pass: (ms: number) => {
      now += ms;
    },
  };
}

describe("looking for a new version", () => {
  let app: ReturnType<typeof phone>;
  beforeEach(() => {
    app = phone();
  });

  it("downloads one that is there, and nothing when there is none", async () => {
    await app.updater.look();
    expect(app.ports.fetch).toHaveBeenCalledOnce();

    app.pass(LOOK_AGAIN_AFTER_MS);
    app.ports.check.mockResolvedValue(false);
    await app.updater.look();
    expect(app.ports.fetch).toHaveBeenCalledOnce();
  });

  it("asks at most once in a while", async () => {
    await app.updater.look();
    app.pass(LOOK_AGAIN_AFTER_MS - 1);
    await app.updater.look();
    expect(app.ports.check).toHaveBeenCalledOnce();

    app.pass(1);
    await app.updater.look();
    expect(app.ports.check).toHaveBeenCalledTimes(2);
  });

  it("does not start a second look over a slow one", async () => {
    app.ports.check.mockReturnValue(new Promise(() => undefined));
    void app.updater.look();
    app.pass(LOOK_AGAIN_AFTER_MS);
    void app.updater.look();
    expect(app.ports.check).toHaveBeenCalledOnce();
  });

  it("reports a check or a download that failed, and tries again later", async () => {
    const offline = new Error("offline");
    app.ports.check.mockRejectedValueOnce(offline);
    await app.updater.look();
    expect(app.ports.onError).toHaveBeenCalledWith(expect.any(String), offline);

    app.pass(LOOK_AGAIN_AFTER_MS);
    app.ports.fetch.mockRejectedValueOnce(offline);
    await app.updater.look();
    expect(app.ports.onError).toHaveBeenCalledTimes(2);

    app.pass(LOOK_AGAIN_AFTER_MS);
    await app.updater.look();
    expect(app.ports.fetch).toHaveBeenCalledTimes(2);
  });
});

describe("running a downloaded version", () => {
  let app: ReturnType<typeof phone>;
  beforeEach(() => {
    app = phone();
  });

  it("waits for a moment that costs nothing", () => {
    app.ports.mayReload.mockReturnValue(false);
    app.updater.apply("v2");
    expect(app.ports.reload).not.toHaveBeenCalled();
    expect(app.ports.lastReload.write).not.toHaveBeenCalled();

    app.ports.mayReload.mockReturnValue(true);
    app.updater.apply("v2");
    app.updater.apply("v2");
    expect(app.ports.reload).toHaveBeenCalledOnce();
  });

  it("never reloads for the same version twice, even after a restart", () => {
    app.updater.apply("v2");
    const rolledBack = app.restart();
    rolledBack.apply("v2");
    expect(app.ports.reload).toHaveBeenCalledOnce();

    rolledBack.apply("v3");
    expect(app.ports.reload).toHaveBeenCalledTimes(2);
  });

  it("does not reload when it cannot remember that it did", () => {
    const full = new Error("disk full");
    app.ports.lastReload.write.mockImplementation(() => {
      throw full;
    });
    app.updater.apply("v2");
    expect(app.ports.reload).not.toHaveBeenCalled();
    expect(app.ports.onError).toHaveBeenCalledWith(expect.any(String), full);
  });

  it("reports a reload that was refused, and leaves that version for the next cold start", async () => {
    const refused = new Error("no runtime");
    app.ports.reload.mockRejectedValueOnce(refused);
    app.updater.apply("v2");
    await vi.waitFor(() =>
      expect(app.ports.onError).toHaveBeenCalledWith(
        expect.any(String),
        refused,
      ),
    );
    app.updater.apply("v2");
    app.updater.apply("v3");
    expect(app.ports.reload).toHaveBeenCalledTimes(2);
  });
});

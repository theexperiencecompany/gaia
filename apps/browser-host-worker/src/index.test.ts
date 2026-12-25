import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("cloudflare:workers", () => ({
  DurableObject: class {
    constructor(
      readonly ctx: unknown,
      readonly env: unknown,
    ) {}
  },
}));

import worker, { BrowserHostContainer, type Env } from "./index.js";

const KEY = "host-key";
const ADDRESS = `https://browsers.test/hosts/${"a".repeat(32)}`;

/** The browser host's port and the container around it, as Cloudflare hands them over. */
class FakeContainer {
  running = false;
  started: ContainerStartupOptions[] = [];
  timeouts: number[] = [];
  crashed = false;
  answer: (request: Request) => Response = () => Response.json({});
  private stopped = Promise.withResolvers<void>();

  start(options: ContainerStartupOptions) {
    this.running = true;
    this.started.push(options);
  }
  async setInactivityTimeout(ms: number) {
    this.timeouts.push(ms);
  }
  async destroy() {
    this.running = false;
    this.stopped.resolve();
  }
  /** The process dies; Cloudflare keeps saying `running` for a while. */
  crash() {
    this.crashed = true;
    this.stopped.resolve();
  }
  async monitor() {
    await this.stopped.promise;
    if (this.crashed) throw new Error("exited 137");
  }
  getTcpPort = (port: number) => ({
    fetch: async (input: string | Request, init?: RequestInit) => {
      expect(port).toBe(8930);
      if (this.crashed) throw new Error("not listening");
      const request = new Request(input, init);
      return new URL(request.url).pathname === "/healthz"
        ? Response.json({ ok: true })
        : this.answer(request);
    },
  });
}

let container: FakeContainer;
let storage: Map<string, unknown>;
let env: Env;

function hostObject(): BrowserHostContainer {
  const ctx = {
    container,
    storage: {
      get: async (key: string) => storage.get(key),
      put: async (key: string, value: unknown) => void storage.set(key, value),
      deleteAll: async () => storage.clear(),
    },
    blockConcurrencyWhile: (work: () => Promise<unknown>) => work(),
  };
  return new BrowserHostContainer(ctx as unknown as DurableObjectState, env);
}

const call = (method: string, path: string, init: RequestInit = {}) =>
  worker.fetch(
    new Request(ADDRESS + path, {
      method,
      headers: { "X-Host-Key": KEY },
      ...init,
    }),
    env,
  );

beforeEach(() => {
  container = new FakeContainer();
  storage = new Map();
  const digestEqual = (a: ArrayBuffer, b: ArrayBuffer) =>
    new Uint8Array(a).every((byte, i) => byte === new Uint8Array(b)[i]);
  Object.assign(crypto.subtle, { timingSafeEqual: digestEqual });
  vi.stubGlobal("scheduler", {
    wait: (ms: number) => new Promise((done) => setTimeout(done, ms)),
  });
  vi.spyOn(console, "error").mockReturnValue(undefined);
  env = {
    BROWSER_HOST_KEY: KEY,
    BROWSER_HOST_FORTRESS: "false",
    FORTRESS_TIMEZONE: "",
    FORTRESS_LANGUAGES: "",
  } as Env;
  const host = hostObject();
  env.BROWSER_HOSTS = {
    getByName: () => host,
  } as unknown as Env["BROWSER_HOSTS"];
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("opening a session", () => {
  it("starts a container told its own address, and passes the host's answer back", async () => {
    container.answer = () => Response.json({ session_id: "s1" });

    const response = await call("POST", "/sessions", { body: "{}" });

    expect(await response.json()).toEqual({ session_id: "s1" });
    expect(container.started).toHaveLength(1);
    expect(container.started[0]).toMatchObject({
      enableInternet: true,
      env: {
        BROWSER_HOST_URL: ADDRESS,
        BROWSER_HOST_KEY: KEY,
        BROWSER_HOST_MAX_SESSIONS: "1",
      },
    });
  });

  it.each([null, "wrong"])(
    "starts nothing for a caller with key %s",
    async (key) => {
      const response = await call("POST", "/sessions", {
        headers: key ? { "X-Host-Key": key } : {},
      });

      expect(response.status).toBe(401);
      expect(container.started).toHaveLength(0);
    },
  );

  it("stops the container when the host refuses the session", async () => {
    container.answer = () =>
      Response.json({ detail: "at_capacity" }, { status: 429 });

    expect((await call("POST", "/sessions")).status).toBe(429);
    expect(container.running).toBe(false);
  });

  it("answers 503 when the container cannot start", async () => {
    container.start = () => {
      throw new Error("no capacity");
    };

    expect((await call("POST", "/sessions")).status).toBe(503);
  });
});

describe("an open session", () => {
  beforeEach(async () => {
    await call("POST", "/sessions");
  });

  it("forwards a call to the host's own path and query", async () => {
    container.answer = (request) => Response.json({ url: request.url });

    const response = await call("GET", "/sessions/s1/load?full=1");

    expect(await response.json()).toEqual({
      url: "http://browser-host/sessions/s1/load?full=1",
    });
  });

  it("keeps the container for as long as the session's lease, and a restart remembers", async () => {
    await call("POST", "/sessions/s1/lease", {
      body: JSON.stringify({ seconds: 1800 }),
    });
    expect(container.timeouts.at(-1)).toBe(1_860_000);

    container.timeouts = [];
    hostObject();
    await vi.waitFor(() => expect(container.timeouts).toEqual([1_860_000]));
  });

  it("returns the login state a close carries, then stops the container", async () => {
    container.answer = () => Response.json({ storage_state: { cookies: [] } });

    const response = await call("DELETE", "/sessions/s1");

    expect(await response.json()).toEqual({ storage_state: { cookies: [] } });
    expect(container.running).toBe(false);
  });

  it("is gone once closed, even while the platform still says running", async () => {
    await call("DELETE", "/sessions/s1");
    container.running = true;

    expect((await call("GET", "/sessions/s1")).status).toBe(404);
  });

  it("is gone when its container crashed", async () => {
    container.crash();

    expect((await call("GET", "/sessions/s1")).status).toBe(404);
  });

  it("is not called gone over one failed call to a container still running", async () => {
    container.answer = () => {
      throw new Error("connection reset");
    };

    expect((await call("GET", "/sessions/s1")).status).toBe(503);
  });
});

it("starts nothing for a session that was never opened", async () => {
  expect((await call("GET", "/sessions/s1")).status).toBe(404);
  expect(container.started).toHaveLength(0);
});

it("knows no address but a host's", async () => {
  const response = await worker.fetch(
    new Request("https://browsers.test/hosts/short/sessions"),
    env,
  );
  expect(response.status).toBe(404);
});

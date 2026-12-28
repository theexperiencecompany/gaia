// @vitest-environment node
import { createRequire } from "node:module";
import { PHASE_PRODUCTION_BUILD } from "next/constants";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { rememberedFor, serverFetch } from "@/lib/api/server";
import { BUILD_RATE_LIMIT_WAITS } from "../../../build-rate-limit.mjs";

const CONFIG_URL = "https://api.example.test/api/v1/integrations/config";

function timeout(): DOMException {
  return new DOMException(
    "The operation was aborted due to timeout",
    "TimeoutError",
  );
}

function rateLimited(retryAfter: string): Response {
  return new Response('{"message":"120 per 1 minute"}', {
    status: 429,
    headers: { "Retry-After": retryAfter },
  });
}

/**
 * Next.js's own request deduplication around network, as it runs in one page's render: it repeats a
 * GET's first answer, and keeps a copy of the body. It needs the server build of React's cache.
 * Its patched fetch first merges init into a Request input, so an init signal no longer opts out.
 */
function nextFetchWithinOneRender(network: typeof fetch): typeof fetch {
  const require = createRequire(import.meta.url);
  const react = require("react") as { cache: unknown };
  const clientCache = react.cache;
  react.cache = <T>(read: (key: string) => T) => {
    const entries = new Map<string, T>();
    return (key: string) => {
      const entry = entries.get(key) ?? read(key);
      entries.set(key, entry);
      return entry;
    };
  };
  try {
    const { createDedupeFetch } =
      require("next/dist/server/lib/dedupe-fetch") as {
        createDedupeFetch: (original: typeof fetch) => typeof fetch;
      };
    const deduped = createDedupeFetch(network);
    return (input, init) => deduped(new Request(input, init));
  } finally {
    react.cache = clientCache;
  }
}

describe("serverFetch", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
    vi.restoreAllMocks();
    fetchMock.mockReset();
  });

  it("carries the server's INTERNAL_API_TOKEN on every attempt", async () => {
    vi.stubEnv("INTERNAL_API_TOKEN", "t0ken");
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock
      .mockRejectedValueOnce(timeout())
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));

    const pending = serverFetch(new Request(CONFIG_URL));
    await vi.runAllTimersAsync();
    await pending;

    const sent = fetchMock.mock.calls.map(([input]) =>
      (input as Request).headers.get("X-Gaia-Internal"),
    );
    expect(sent).toEqual(["t0ken", "t0ken"]);
  });

  it("retries a build-time timeout and returns the response that arrives", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock
      .mockRejectedValueOnce(timeout())
      .mockRejectedValueOnce(timeout())
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));

    const pending = serverFetch(new Request(CONFIG_URL));
    await vi.runAllTimersAsync();

    expect((await pending).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("fails the build when the API stays down past every retry", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockRejectedValue(timeout());

    const pending = serverFetch(new Request(CONFIG_URL));
    const outcome = expect(pending).rejects.toThrow("timeout");
    await vi.runAllTimersAsync();

    await outcome;
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it.each([502, 503, 504])(
    "retries a build-time %i from the gateway and returns the answer that follows",
    async (status) => {
      vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
      fetchMock
        .mockResolvedValueOnce(new Response("<html></html>", { status }))
        .mockResolvedValueOnce(new Response("{}", { status: 200 }));

      const pending = serverFetch(new Request(CONFIG_URL));
      await vi.runAllTimersAsync();

      expect((await pending).status).toBe(200);
      expect(fetchMock).toHaveBeenCalledTimes(2);
    },
  );

  it("hands the build the 504 when the gateway stays down past every retry", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockImplementation(
      async () => new Response("<html></html>", { status: 504 }),
    );

    const pending = serverFetch(new Request(CONFIG_URL));
    await vi.runAllTimersAsync();

    expect((await pending).status).toBe(504);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("returns a build-time 500 at once, since the API itself answered", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockResolvedValue(new Response("{}", { status: 500 }));

    expect((await serverFetch(new Request(CONFIG_URL))).status).toBe(500);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("returns a visitor's 504 at once", async () => {
    fetchMock.mockResolvedValue(new Response("<html></html>", { status: 504 }));

    expect((await serverFetch(new Request(CONFIG_URL))).status).toBe(504);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("waits out a build-time 429 for its Retry-After, then returns the answer", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock
      .mockResolvedValueOnce(rateLimited("7"))
      .mockResolvedValueOnce(new Response("{}", { status: 200 }));

    const pending = serverFetch(new Request(CONFIG_URL));
    await vi.advanceTimersByTimeAsync(6_999);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);

    expect((await pending).status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each<[string, () => Promise<Response>]>([
    ["429", async () => rateLimited("30")],
    ["503", async () => new Response("gateway", { status: 503 })],
    ["timeout", () => Promise.reject(timeout())],
  ])(
    "reaches the API again after a build-time %s inside a Next.js render",
    async (_failure, fail) => {
      vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
      vi.stubGlobal("fetch", nextFetchWithinOneRender(fetchMock));
      fetchMock
        .mockImplementationOnce(fail)
        .mockImplementation(async () => new Response("{}", { status: 200 }));

      const pending = serverFetch(new Request(CONFIG_URL));
      await vi.runAllTimersAsync();

      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect((await pending).status).toBe(200);
    },
  );

  it("hands the build the 429 once the refusals outlast the bound", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockImplementation(async () => rateLimited("1"));

    const pending = serverFetch(new Request(CONFIG_URL));
    await vi.runAllTimersAsync();

    expect((await pending).status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(BUILD_RATE_LIMIT_WAITS + 1);
  });

  it("does not wait out a build-time 429 whose Retry-After is past the window", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockResolvedValue(rateLimited("3600"));

    expect((await serverFetch(new Request(CONFIG_URL))).status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("hands back a build-time 429 that names no Retry-After", async () => {
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    fetchMock.mockResolvedValue(new Response("{}", { status: 429 }));

    expect((await serverFetch(new Request(CONFIG_URL))).status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("returns a visitor's 429 at once", async () => {
    fetchMock.mockResolvedValue(rateLimited("7"));

    expect((await serverFetch(new Request(CONFIG_URL))).status).toBe(429);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("gives a visitor's request one attempt", async () => {
    fetchMock.mockRejectedValue(timeout());

    await expect(serverFetch(new Request(CONFIG_URL))).rejects.toThrow(
      "timeout",
    );
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("bounds each attempt with a longer timeout at build time than at request time", async () => {
    fetchMock.mockResolvedValue(new Response("{}"));
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");

    await serverFetch(new Request(CONFIG_URL));
    vi.stubEnv("NEXT_PHASE", PHASE_PRODUCTION_BUILD);
    await serverFetch(new Request(CONFIG_URL));

    expect(timeoutSpy.mock.calls).toEqual([[10_000], [30_000]]);
  });
});

describe("rememberedFor", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("reads once for every caller until the time is up, then again", async () => {
    const read = vi.fn(async () => `read ${read.mock.calls.length}`);
    const remembered = rememberedFor(60_000, read);

    expect([await remembered(), await remembered()]).toEqual([
      "read 1",
      "read 1",
    ]);
    vi.advanceTimersByTime(59_999);
    expect(await remembered()).toBe("read 1");
    vi.advanceTimersByTime(1);
    expect(await remembered()).toBe("read 2");
  });

  it("does not keep a failed read", async () => {
    const read = vi
      .fn<() => Promise<string>>()
      .mockRejectedValueOnce(new Error("down"))
      .mockResolvedValue("up");
    const remembered = rememberedFor(60_000, read);

    await expect(remembered()).rejects.toThrow("down");
    expect(await remembered()).toBe("up");
  });
});

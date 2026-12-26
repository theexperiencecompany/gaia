import { gzipSync } from "node:zlib";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { wakeMascot } from "./mascot";
import type { MascotFiles } from "./mascot.types";

const ANIMATION = "the animation";
const realFetch = fetch;

/** A player that only keeps what it is given to play, and where it is told to load itself from. */
function recorder() {
  const played: string[] = [];
  const loadedFrom: string[] = [];
  class Rive {
    viewModelInstance = null;
    constructor({
      buffer,
      onLoad,
    }: { buffer: ArrayBuffer; onLoad: () => void }) {
      played.push(new TextDecoder().decode(buffer));
      queueMicrotask(onLoad);
    }
  }
  const code = {
    Rive,
    Layout: class {},
    Alignment: {},
    Fit: {},
    RuntimeLoader: {
      setWasmUrl: (url: string) => loadedFrom.push(url),
      setWasmFallbackUrl: () => undefined,
      awaitInstance: () => Promise.resolve(),
    },
  } as unknown as MascotFiles["player"]["code"];
  return { played, loadedFrom, player: { code, wasm: "player.wasm" } };
}

beforeEach(() => vi.stubGlobal("window", {}));
afterEach(() => vi.unstubAllGlobals());

it.each([
  ["packed, as most hosts send it", "application/gzip", gzipSync(ANIMATION)],
  ["unpacked, as GAIA Cloud sends it", "application/x-rive", ANIMATION],
])("plays the animation %s", async (_how, type, body) => {
  vi.stubGlobal(
    "fetch",
    async () => new Response(body, { headers: { "content-type": type } }),
  );
  const { played, player } = recorder();

  await wakeMascot({} as HTMLCanvasElement, {
    animation: `gaia ${type}`,
    player,
  }).catch(() => undefined);

  expect(played).toEqual([ANIMATION]);
});

const PAGE = "https://gaia.test/login";

/** What the page started before this code arrived. */
function started(files: Record<string, Promise<Response>>) {
  for (const file of Object.values(files)) file.catch(() => undefined);
  vi.stubGlobal("window", {
    location: { href: PAGE },
    gaiaFiles: Object.fromEntries(
      Object.entries(files).map(([url, file]) => [
        new URL(url, PAGE).href,
        file,
      ]),
    ),
  });
}

it("uses the downloads the page started, and asks for neither file again", async () => {
  const fetched = vi.fn();
  vi.stubGlobal("fetch", fetched);
  started({
    "early.riv": Promise.resolve(
      new Response(ANIMATION, {
        headers: { "content-type": "application/x-rive" },
      }),
    ),
    "early.wasm": Promise.resolve(new Response("the player")),
  });
  const { played, loadedFrom, player } = recorder();
  const files = {
    animation: "early.riv",
    player: { ...player, wasm: "early.wasm" },
  };

  // Two on one page: the second must not go back for the player either.
  for (let gaia = 0; gaia < 2; gaia++)
    await wakeMascot({} as HTMLCanvasElement, files).catch(() => undefined);

  expect(fetched).not.toHaveBeenCalled();
  expect(played).toEqual([ANIMATION, ANIMATION]);
  expect(loadedFrom).toEqual([expect.stringMatching(/^blob:/)]);
  // Let go once the player has it, or the page holds a megabyte for good.
  await expect(realFetch(loadedFrom[0])).rejects.toThrow();
});

/** Its headers arrive, then the line drops. */
const cutOff = async () =>
  new Response(
    new ReadableStream({
      pull: (body) => body.error(new TypeError("network error")),
    }),
  );
const refused = async () => new Response("", { status: 503 });
const offline = () => Promise.reject(new TypeError("offline"));

it.each([
  ["never answered", { animation: offline, player: offline }],
  ["was refused", { animation: refused, player: refused }],
  ["broke off", { animation: cutOff, player: cutOff }],
])(
  "asks for a file itself when the page's own download %s",
  async (how, early) => {
    vi.stubGlobal(
      "fetch",
      async () =>
        new Response(ANIMATION, {
          headers: { "content-type": "application/x-rive" },
        }),
    );
    started({
      [`${how}.riv`]: early.animation(),
      [`${how}.wasm`]: early.player(),
    });
    const { played, loadedFrom, player } = recorder();

    await wakeMascot({} as HTMLCanvasElement, {
      animation: `${how}.riv`,
      player: { ...player, wasm: `${how}.wasm` },
    }).catch(() => undefined);

    expect(played).toEqual([ANIMATION]);
    expect(loadedFrom).toEqual([`${how}.wasm`]);
  },
);

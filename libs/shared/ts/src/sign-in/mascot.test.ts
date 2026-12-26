import { gzipSync } from "node:zlib";
import { afterEach, expect, it, vi } from "vitest";
import { wakeMascot } from "./mascot";
import type { MascotFiles } from "./mascot.types";

const ANIMATION = "the animation";

/** A player that only keeps what it is given to play. */
function recorder() {
  const played: string[] = [];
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
      setWasmUrl: () => undefined,
      setWasmFallbackUrl: () => undefined,
      awaitInstance: () => Promise.resolve(),
    },
  } as unknown as MascotFiles["player"]["code"];
  return { played, player: { code, wasm: "player.wasm" } };
}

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

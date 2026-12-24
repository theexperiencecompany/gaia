import { afterEach, describe, expect, it, vi } from "vitest";
import { withCartoKey } from "@/lib/cartoKey";

const TILE = "https://a.basemaps.cartocdn.com/dark_all/14/4825/6156@2x.png";

afterEach(() => vi.unstubAllEnvs());

describe("withCartoKey", () => {
  it("adds the key to a CARTO tile", () => {
    vi.stubEnv("NEXT_PUBLIC_CARTO_BASEMAPS_KEY", "k1");
    expect(withCartoKey(TILE).url).toBe(`${TILE}?key=k1`);
  });

  it("keeps a query the address already has", () => {
    vi.stubEnv("NEXT_PUBLIC_CARTO_BASEMAPS_KEY", "k1");
    expect(withCartoKey(`${TILE}?v=2`).url).toBe(`${TILE}?v=2&key=k1`);
  });

  it("does not repeat the key CARTO already put in a style's own addresses", () => {
    vi.stubEnv("NEXT_PUBLIC_CARTO_BASEMAPS_KEY", "k1");
    expect(withCartoKey(`${TILE}?key=k1`).url).toBe(`${TILE}?key=k1`);
  });

  it("never sends the key to another host", () => {
    vi.stubEnv("NEXT_PUBLIC_CARTO_BASEMAPS_KEY", "k1");
    const other = "https://example.com/basemaps.cartocdn.com/1.png";
    expect(withCartoKey(other).url).toBe(other);
  });

  it("leaves the address alone when no key is set", () => {
    vi.stubEnv("NEXT_PUBLIC_CARTO_BASEMAPS_KEY", "");
    expect(withCartoKey(TILE).url).toBe(TILE);
  });
});

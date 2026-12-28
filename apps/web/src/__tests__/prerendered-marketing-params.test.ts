import { afterEach, describe, expect, it, vi } from "vitest";
import { prerenderedMarketingParams } from "@/lib/selfhost";

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("prerenderedMarketingParams", () => {
  it("prerenders every marketing page on hosted GAIA", async () => {
    vi.stubEnv("NEXT_PUBLIC_GAIA_SELFHOST", "");

    await expect(
      prerenderedMarketingParams(async () => [{ slug: "a" }, { slug: "b" }]),
    ).resolves.toEqual([{ slug: "a" }, { slug: "b" }]);
  });

  it("prerenders no marketing page and loads nothing on a self-host build", async () => {
    vi.stubEnv("NEXT_PUBLIC_GAIA_SELFHOST", "true");
    const load = vi.fn(async () => [{ slug: "a" }]);

    await expect(prerenderedMarketingParams(load)).resolves.toEqual([]);
    expect(load).not.toHaveBeenCalled();
  });

  it("loads only the page web-screens looks at, the first by address, when asked for a sample", async () => {
    vi.stubEnv("NEXT_PUBLIC_GAIA_SELFHOST", "");
    vi.stubEnv("PRERENDER_SAMPLE", "true");

    await expect(
      prerenderedMarketingParams(() => [
        { slug: "notion" },
        { slug: "akiflow" },
        { slug: "motion" },
      ]),
    ).resolves.toEqual([{ slug: "akiflow" }]);
    await expect(prerenderedMarketingParams(() => [])).resolves.toEqual([]);
  });

  it("keeps the first page plus canonical smoke slugs on CI smoke builds", async () => {
    vi.stubEnv("NEXT_PUBLIC_GAIA_SELFHOST", "");
    vi.stubEnv("PRERENDER_SAMPLE", "");
    vi.stubEnv("PRERENDER_SMOKE", "true");

    await expect(
      prerenderedMarketingParams(() => [
        { slug: "notion" },
        { slug: "akiflow" },
        { slug: "motion" },
        { slug: "ical" },
      ]),
    ).resolves.toEqual([
      { slug: "akiflow" },
      { slug: "ical" },
      { slug: "motion" },
    ]);
  });
});

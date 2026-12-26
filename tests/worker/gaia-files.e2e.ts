import { test } from "@e2e-dev/web";
import { expect } from "e2e";

/**
 * GAIA's player and animation are most of what a first visit downloads. Safari fetched both twice:
 * it does not hand a preload still on its way to the code that asks for the same file.
 */
const PAGES = [
  { page: "/login", alive: ".gaia-sign-in.is-alive" },
  { page: "/", alive: "canvas:not(.opacity-0)" },
];

for (const { page, alive } of PAGES) {
  test(`${page} downloads GAIA's player and animation once each`, async ({
    app,
    browser,
  }) => {
    await app.open(page);
    // Drawn, so whatever was going to ask for the files has.
    await expect(browser.locator(alive).first()).toBeVisible();

    const asked = await browser.evaluate(() =>
      performance
        .getEntriesByType("resource")
        .map((entry) => new URL(entry.name))
        .filter((url) => url.origin === location.origin)
        .map((url) => /(player|gaia)\.[^/]*\.(wasm|gz)$/.exec(url.pathname))
        .flatMap((file) => (file ? [`${file[1]}.${file[2]}`] : []))
        .sort(),
    );
    expect(asked).toEqual(["gaia.gz", "player.wasm"]);
  });
}

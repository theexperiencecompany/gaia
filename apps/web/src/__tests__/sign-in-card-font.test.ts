import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const FONTS = path.join(process.cwd(), "src/app/fonts");
const CARD_CSS = path.join(
  process.cwd(),
  "../../libs/shared/ts/src/sign-in/style.css",
);

/** The card's CSS is shared with the desktop app, so nothing else ties it to the site's font names. */
describe("the sign-in card's font", () => {
  it("is one the site loads", () => {
    const loaded = readdirSync(FONTS)
      .filter((file) => file.endsWith(".ts"))
      .flatMap((file) => [
        ...readFileSync(path.join(FONTS, file), "utf8").matchAll(
          /variable: "(--font-[\w-]+)"/g,
        ),
      ])
      .map(([, name]) => name);
    const asked = [
      ...readFileSync(CARD_CSS, "utf8").matchAll(/var\((--font-[\w-]+)/g),
    ].map(([, name]) => name);

    expect(asked).not.toHaveLength(0);
    expect(loaded).toEqual(expect.arrayContaining(asked));
  });
});

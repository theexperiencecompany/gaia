import { globSync, readFileSync } from "node:fs";
import path from "node:path";
import postcss from "postcss";
import { expect, it } from "vitest";

/** The linters read TypeScript only, so a colour written in a stylesheet would slip past them. */
const WEB_DIR = path.resolve(__dirname, "../..");
// The palette itself: every value here has a name and, where it needs one, a light and a dark side.
const PALETTE = /styles\/(tokens|theme|roles|surfaces)\.css$/;
const COLOR =
  /#[\da-f]{3,8}\b|\b(?:rgba?|hsla?|oklch|oklab)\(\s*[\d.]|(?<![\w-])(?:white|black)(?![\w-])/i;

it("names every colour in the palette and nowhere else", () => {
  const written = globSync("src/**/*.css", { cwd: WEB_DIR })
    .filter((file) => !file.includes("/generated/") && !PALETTE.test(file))
    .flatMap((file) => {
      const found: string[] = [];
      postcss
        .parse(readFileSync(path.join(WEB_DIR, file), "utf8"))
        .walkDecls((decl) => {
          if (COLOR.test(decl.value))
            found.push(
              `${file}:${decl.source?.start?.line} ${decl.prop}: ${decl.value}`,
            );
        });
      return found;
    });
  expect(written).toEqual([]);
});

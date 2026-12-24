import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const read = (file: string) =>
  readFileSync(path.resolve(__dirname, file), "utf8").replace(
    /\/\*[\s\S]*?\*\//g,
    "",
  );
const colors = read("../../../../libs/shared/ts/src/styles/colors.css");
const rules = [
  ...read("../app/styles/surfaces.css").matchAll(/(:is\([^{]+)\{([^}]+)\}/g),
]
  .filter(([, , body]) => body.includes("--color-panel:"))
  .map(([, selectors, body]) => ({
    // Every selector is the same :is(...) list repeated once per level, then > *.
    depths: selectors
      .split(/> \*,?/)
      .slice(0, -1)
      .map((selector) => selector.split(":is(").length - 1),
    lists: selectors.split(":is(").slice(1),
    light: new Map(
      [...body.matchAll(/--color-([\w-]+): light-dark\((#\w+),/g)].map(
        ([, name, value]) => [name, value],
      ),
    ),
  }));

/** The roles that fill a box light draws as a sheet or as white. */
const SHEET = colors.match(/--color-panel: light-dark\((#\w+),/)?.[1];
const SURFACES = [
  ...colors.matchAll(/--color-([\w-]+): light-dark\((#\w+),/g),
].flatMap(([, name, light]) => (light === SHEET ? [name] : []));

describe("a surface is never the shade of what it sits on", () => {
  it("covers every depth once, white on the sheet and the sheet on white", () => {
    expect(rules.map((rule) => rule.depths)).toEqual([
      [1, 3, 5],
      [2, 4, 6],
    ]);
  });

  it.each(["sidebar", "input", "glass", ...SURFACES])(
    "bg-%s decides the shade of what sits on it",
    (name) => {
      for (const { lists } of rules)
        for (const list of lists) expect(list).toMatch(`.bg-${name},`);
    },
  );

  it("alternates dark's two sheets from whichever the outermost surface is", () => {
    const css = read("../app/styles/surfaces.css");
    expect(
      [...css.matchAll(/--dark-(odd|even): (#\w+);/g)].map((m) => m[2]),
    ).toEqual(["#27272a", "#18181b", "#18181b", "#27272a"]);
    for (const name of ["sidebar", "panel", "card", "inset", "raised"])
      expect(
        [
          ...css.matchAll(
            new RegExp(
              `--color-${name}: light-dark\\(#\\w+, var\\((.+?)\\)`,
              "g",
            ),
          ),
        ].map((m) => m[1]),
      ).toEqual(["--dark-odd", "--dark-even"]);
  });

  it.each(["sidebar", ...SURFACES])(
    "bg-%s takes the other shade at each depth",
    (name) => {
      expect(rules.map(({ light }) => light.get(name))).toEqual([
        "#ffffff",
        SHEET,
      ]);
    },
  );
});

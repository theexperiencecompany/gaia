import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const DIR = path.join(import.meta.dirname, "../src/first-launch");

describe("the first launch's stylesheet", () => {
  it("names only files that exist, since the build ships a missing one without a word", () => {
    const css = readFileSync(path.join(DIR, "style.css"), "utf8");
    const files = [...css.matchAll(/url\("(\.[^"]+)"\)/g)].map(
      ([, file]) => file,
    );

    expect(files).not.toHaveLength(0);
    expect(files.filter((file) => !existsSync(path.join(DIR, file)))).toEqual(
      [],
    );
  });
});

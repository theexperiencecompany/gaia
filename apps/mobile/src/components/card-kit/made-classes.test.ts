import { globSync, readFileSync } from "node:fs";
import path from "node:path";
import { nativeClasses } from "@gaia/shared/cards/native-classes";
import { expect, it } from "vitest";

const CARDS = path.resolve("../../libs/shared/ts/src/cards");
const read = (folder: string) =>
  globSync("**/*.{ts,tsx}", { cwd: folder })
    .filter((file) => !file.includes(".test."))
    .map((file) => readFileSync(path.join(folder, file), "utf8"))
    .join("\n");

const cards = read(CARDS);
/** What Tailwind reads: it only makes a class that is written out somewhere here. */
const written = `${cards}\n${read(path.resolve("src"))}\n${readFileSync("global.css", "utf8")}`;

it("every class the phone makes out of a card's own is written out somewhere", () => {
  const made = [
    ...cards.matchAll(/(?<![\w-])(?:divide-[a-z][\w-]*|space-[xy]-[\d.]+)/g),
  ]
    .map(([name]) => nativeClasses(`flex ${name}`))
    .flatMap(({ box, divider = "" }) => `${box} ${divider}`.split(/\s+/))
    .filter(Boolean);
  const missing = new Set(
    made.filter(
      (name) => !new RegExp(`(?<![\\w-])${name}(?![\\w.-])`).test(written),
    ),
  );
  expect([...missing]).toEqual([]);
});

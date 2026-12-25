/** A live translated comparison or alternative says what its English page says: nothing left in English, no item missing, and every table row under its own label. */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { defaultLocale, locales } from "@/i18n/config";

const DATA_DIR = path.join(process.cwd(), "public", "data");
const FAMILIES = ["comparisons", "alternatives"] as const;
/** Shorter strings are often names and app lists, the same in every language. */
const PROSE_LENGTH = 60;

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

function readJson(...segments: string[]): Json {
  return JSON.parse(
    readFileSync(path.join(DATA_DIR, ...segments), "utf8"),
  ) as Json;
}

/** Where the translation is out of step with its English entry. */
function* outOfStep(
  english: Json,
  translated: Json,
  at: string,
): Generator<string> {
  if (typeof english === "string") {
    if (english === translated && english.length > PROSE_LENGTH)
      yield `${at} is still English`;
  } else if (Array.isArray(english) && Array.isArray(translated)) {
    // A locale may add questions its readers search for, never table rows.
    const isTable = /ows$/.test(at);
    if (
      translated.length < english.length ||
      (isTable && translated.length > english.length)
    )
      yield `${at} has ${translated.length} items, the English has ${english.length}`;
    for (const [i, item] of translated.entries())
      if (i in english) yield* outOfStep(english[i], item, `${at}.${i}`);
  } else if (
    english &&
    translated &&
    typeof english === "object" &&
    typeof translated === "object" &&
    !Array.isArray(english) &&
    !Array.isArray(translated)
  ) {
    for (const [key, value] of Object.entries(translated))
      if (key in english && key !== "keywords")
        yield* outOfStep(english[key], value, `${at}.${key}`);
  }
}

describe("translated rival pages", () => {
  it.each(locales.filter((locale) => locale !== defaultLocale))(
    "%s is in step with the English",
    (locale) => {
      const problems = FAMILIES.flatMap((family) => {
        const overlay = readJson("i18n", family, `${locale}.json`) as Record<
          string,
          Json
        >;
        return (readJson(family, "_slugs.json") as string[]).flatMap((slug) => {
          return overlay[slug] === undefined
            ? []
            : [
                ...outOfStep(
                  readJson(family, `${slug}.json`),
                  overlay[slug],
                  `${family}/${slug}`,
                ),
              ];
        });
      });
      expect(problems).toEqual([]);
    },
  );
});

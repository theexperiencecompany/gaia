/** A live translated comparison or alternative says what its English page says: nothing left in English, no item missing, and every table row under its own label. */
import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { defaultLocale, locales } from "@/i18n/config";

const DATA_DIR = path.join(process.cwd(), "public", "data");
const FAMILIES = ["comparisons", "alternatives"] as const;
/** Names and app lists stay the same in every language, so only a string with this many plain words counts. */
const PROSE_WORDS = 3;
/** Real translations stay under this share: "app", "desktop" and "email" travel between languages. */
const COPIED_SHARE = 0.7;

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

function readJson(...segments: string[]): Json {
  return JSON.parse(
    readFileSync(path.join(DATA_DIR, ...segments), "utf8"),
  ) as Json;
}

/** The words written in lowercase, which leaves out names, web addresses and n8n. */
function plainWords(text: string): string[] {
  return (
    text.match(/(?<=^|[\s(])\p{Ll}[\p{L}'’-]*(?=[),.:;!?]*(?:\s|$))/gu) ?? []
  );
}

function hasProse(value: Json): boolean {
  if (typeof value === "string") return plainWords(value).length >= PROSE_WORDS;
  return (
    value !== null &&
    typeof value === "object" &&
    Object.values(value).some(hasProse)
  );
}

/** Copied from today's English page, or from an older wording of it. */
function isStillEnglish(english: string, translated: string): boolean {
  const words = plainWords(english);
  const kept = new Set(plainWords(translated));
  const copied = words.filter((word) => kept.has(word)).length;
  return words.length >= PROSE_WORDS && copied / words.length >= COPIED_SHARE;
}

type JsonObject = { [key: string]: Json };

function isObject(value: Json): value is JsonObject {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function* listOutOfStep(
  english: Json[],
  translated: Json[],
  at: string,
): Generator<string> {
  // A locale may add questions its readers search for, never table rows.
  const isTable = at.endsWith("ows");
  if (
    translated.length < english.length ||
    (isTable && translated.length > english.length)
  )
    yield `${at} has ${translated.length} items, the English has ${english.length}`;
  for (const [i, item] of translated.entries())
    if (i in english) yield* outOfStep(english[i], item, `${at}.${i}`);
}

function* fieldsOutOfStep(
  english: JsonObject,
  translated: JsonObject,
  at: string,
): Generator<string> {
  for (const [key, value] of Object.entries(english)) {
    if (key === "keywords") continue;
    if (key in translated)
      yield* outOfStep(value, translated[key], `${at}.${key}`);
    else if (hasProse(value)) yield `${at}.${key} is not translated`;
  }
}

/** Where the translation is out of step with its English entry. */
function* outOfStep(
  english: Json,
  translated: Json,
  at: string,
): Generator<string> {
  if (typeof english === "string" && typeof translated === "string") {
    if (isStillEnglish(english, translated)) yield `${at} is still English`;
  } else if (Array.isArray(english) && Array.isArray(translated)) {
    yield* listOutOfStep(english, translated, at);
  } else if (isObject(english) && isObject(translated)) {
    yield* fieldsOutOfStep(english, translated, at);
  }
}

type Family = (typeof FAMILIES)[number];
type Entry = JsonObject & { name: string };

function liveSlugs(family: Family): string[] {
  return readJson(family, "_slugs.json") as string[];
}

function readEntry(family: Family, slug: string): Entry {
  return readJson(family, `${slug}.json`) as Entry;
}

/** One line per problem on a live page of this locale, English entry beside its translation. */
function problemsIn(
  locale: string,
  check: (english: Entry, translated: Json, at: string) => Iterable<string>,
): string[] {
  return FAMILIES.flatMap((family) => {
    const overlay = readJson("i18n", family, `${locale}.json`) as JsonObject;
    return liveSlugs(family).flatMap((slug) => [
      ...check(
        readEntry(family, slug),
        overlay[slug] ?? {},
        `${family}/${slug}`,
      ),
    ]);
  });
}

const RIVALS = new Set(
  FAMILIES.flatMap((family) =>
    liveSlugs(family).map((slug) => readEntry(family, slug).name),
  ),
);

/** Questions about a product its English page never names: another page's FAQ. */
function* foreignQuestions(
  english: Entry,
  translated: Json,
  at: string,
): Generator<string> {
  const page = JSON.stringify(english);
  const faqs = isObject(translated) ? (translated.faqs ?? []) : [];
  for (const { question } of faqs as { question: string }[])
    for (const rival of RIVALS)
      if (question.includes(rival) && !page.includes(rival))
        yield `${at} asks about ${rival}: ${question}`;
}

describe.each(locales.filter((locale) => locale !== defaultLocale))(
  "translated rival pages in %s",
  (locale) => {
    it("are in step with the English", () => {
      expect(problemsIn(locale, outOfStep)).toEqual([]);
    });

    it("ask only about products their English page names", () => {
      expect(problemsIn(locale, foreignQuestions)).toEqual([]);
    });
  },
);

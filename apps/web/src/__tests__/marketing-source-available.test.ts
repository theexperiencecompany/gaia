/**
 * GAIA is source-available (PolyForm Noncommercial), not open source. Translated
 * FAQs answered "Is GAIA open source?" with "Yes, fully open source" on dozens of
 * pages. Every FAQ that asks whether GAIA is open source answers with the licence.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const DATA_DIR = path.join(process.cwd(), "public", "data");
const FAMILIES = [
  "alternatives",
  "comparisons",
  "glossary",
  "personas",
  "guides",
];

/** "Open source" as any of the seven locales writes it. */
const OPEN_SOURCE =
  /open[- ]source|open code|código abierto|código aberto|source ouverte|code ouvert|quelloffen|オープンソース|오픈\s?소스/i;
/** The licence named the way any locale names it. */
const SOURCE_AVAILABLE =
  /source[- ]available|code source disponible|código disponible|código disponível|ソースコード公開|ソース公開|소스 공개|PolyForm/i;

interface Faq {
  readonly question: string;
  readonly answer: string;
}

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

function* faqs(node: Json, at: string): Generator<[string, Faq]> {
  if (Array.isArray(node)) {
    for (const [i, child] of node.entries()) yield* faqs(child, `${at}[${i}]`);
  } else if (node && typeof node === "object") {
    if (typeof node.question === "string" && typeof node.answer === "string") {
      yield [at, { question: node.question, answer: node.answer }];
      return;
    }
    for (const [key, child] of Object.entries(node))
      yield* faqs(child, `${at}.${key}`);
  }
}

function dataFiles(): string[] {
  return FAMILIES.flatMap((family) => [
    ...readdirSync(path.join(DATA_DIR, family)).map((f) => `${family}/${f}`),
    ...(family === "guides"
      ? []
      : readdirSync(path.join(DATA_DIR, "i18n", family)).map(
          (f) => `i18n/${family}/${f}`,
        )),
  ]);
}

function unqualifiedAnswers(): string[] {
  return dataFiles().flatMap((file) => {
    const data = JSON.parse(
      readFileSync(path.join(DATA_DIR, file), "utf8"),
    ) as Json;
    return [...faqs(data, "")].flatMap(([at, faq]) =>
      faq.question.includes("GAIA") &&
      OPEN_SOURCE.test(faq.question) &&
      !SOURCE_AVAILABLE.test(faq.answer)
        ? [`${file}${at}`]
        : [],
    );
  });
}

describe("source-available wording", () => {
  it("answers every 'is GAIA open source' FAQ with its licence", () => {
    expect(unqualifiedAnswers()).toEqual([]);
  });
});

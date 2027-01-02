/**
 * Two claims marketing copy must get right. GAIA is open source under the AGPL-3.0, for
 * businesses too. And it runs on outside AI models, so no FAQ says the data it works on
 * never reaches them (the privacy policy's section 3.1).
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import { getAllFAQs } from "@/lib/faq";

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
/** The licence GAIA left behind, or its conditions, in any locale. */
const OLD_LICENCE =
  /PolyForm|non-?commercial (?:use|licen|self-host)|nicht-?kommerzielle[nr]? (?:Nutzung|Lizenz)|uso no comercial|uso não comercial|usage non commercial|非商用利用|비상업적 용도|sense of the OSI|OSI sense/i;

/** A promise that model providers never receive the data, which no plan can keep. */
const NEVER_REACHES_A_MODEL =
  /never shared? (?:it |your data |data )?with (?:ai |model )|no third party processes/i;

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

function readData(file: string): Json {
  return JSON.parse(readFileSync(path.join(DATA_DIR, file), "utf8"));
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

function answersWithoutOpenSource(): string[] {
  return dataFiles().flatMap((file) =>
    [...faqs(readData(file), "")].flatMap(([at, faq]) =>
      /\bis GAIA (?:\w+ )?open[- ]source/i.test(faq.question) &&
      !OPEN_SOURCE.test(faq.answer)
        ? [`${file}${at}`]
        : [],
    ),
  );
}

function oldLicenceClaims(): string[] {
  const inData = dataFiles().filter((file) =>
    OLD_LICENCE.test(readFileSync(path.join(DATA_DIR, file), "utf8")),
  );
  const onFaqPage = getAllFAQs().flatMap((faq) =>
    OLD_LICENCE.test(faq.answer) ? [faq.question] : [],
  );
  return [...onFaqPage, ...inData];
}

function falsePrivacyAnswers(): string[] {
  const inData = dataFiles().flatMap((file) =>
    [...faqs(readData(file), "")].flatMap(([at, faq]) =>
      NEVER_REACHES_A_MODEL.test(faq.answer) ? [`${file}${at}`] : [],
    ),
  );
  const onFaqPage = getAllFAQs().flatMap((faq) =>
    NEVER_REACHES_A_MODEL.test(faq.answer) ? [faq.question] : [],
  );
  return [...onFaqPage, ...inData];
}

describe("data-sharing wording", () => {
  it("never says the data GAIA works on is kept from its AI models", () => {
    expect(falsePrivacyAnswers()).toEqual([]);
  });
});

describe("licence wording", () => {
  it("answers every 'is GAIA open source' FAQ by saying it is", () => {
    expect(answersWithoutOpenSource()).toEqual([]);
  });

  it("never says GAIA is limited to noncommercial use", () => {
    expect(oldLicenceClaims()).toEqual([]);
  });
});

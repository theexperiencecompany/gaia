/** Every guide in _slugs.json is served by the [guide] route, so no static landing route may share its path. */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { getGuide } from "@/features/guides/data/guidesData";

const GUIDES_DIR = path.join(process.cwd(), "public", "data", "guides");
const GLOSSARY_DIR = path.join(process.cwd(), "public", "data", "glossary");
// squirrel's full crawl flagged /ai-desktop-assistant as an orphan with one inbound link.
const MIN_INBOUND_LINKS = 2;
const LANDING_DIR = path.join(
  process.cwd(),
  "src",
  "app",
  "[locale]",
  "(landing)",
);
// The answer sits in a large box under the H1: two sentences, never a paragraph wall.
const ANSWER_MAX_WORDS = 45;

const slugs: string[] = JSON.parse(
  readFileSync(path.join(GUIDES_DIR, "_slugs.json"), "utf8"),
);

interface GuideLinks {
  readonly related: readonly { readonly href: string }[];
}

/** How many other guides' related lists and glossary terms' relatedGuide point at each path. */
function inboundLinkCounts(): Map<string, number> {
  const fromGuides = slugs.flatMap((slug) => {
    const guide: GuideLinks = JSON.parse(
      readFileSync(path.join(GUIDES_DIR, `${slug}.json`), "utf8"),
    );
    return guide.related
      .map((link) => link.href)
      .filter((href) => href !== `/${slug}`);
  });
  const fromGlossary = readdirSync(GLOSSARY_DIR)
    .filter((file) => file.endsWith(".json") && !file.startsWith("_"))
    .flatMap((file) => {
      const term: { relatedGuide?: string } = JSON.parse(
        readFileSync(path.join(GLOSSARY_DIR, file), "utf8"),
      );
      return term.relatedGuide ? [`/${term.relatedGuide}`] : [];
    });
  const counts = new Map<string, number>();
  for (const href of [...fromGuides, ...fromGlossary]) {
    counts.set(href, (counts.get(href) ?? 0) + 1);
  }
  return counts;
}

/** The static path segments the landing group serves, which win over the [guide] route. */
function staticLandingSegments(): string[] {
  return readdirSync(LANDING_DIR, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && !entry.name.startsWith("["))
    .map((entry) => entry.name);
}

describe("guide pages", () => {
  it("gives no guide a path a static landing route already serves", () => {
    const shadowed = staticLandingSegments().filter((dir) =>
      slugs.includes(dir),
    );
    expect(shadowed).toEqual([]);
  });

  it("links every guide from at least two other guides or glossary terms", () => {
    const counts = inboundLinkCounts();
    const underLinked = slugs.filter(
      (slug) => (counts.get(`/${slug}`) ?? 0) < MIN_INBOUND_LINKS,
    );
    expect(underLinked).toEqual([]);
  });

  it.each(slugs)("loads %s with its own slug", async (slug) => {
    const guide = await getGuide(slug);
    expect(guide.slug).toBe(slug);
  });

  it.each(slugs)("opens %s with a short answer", async (slug) => {
    const guide = await getGuide(slug);
    expect(guide.answer.split(/\s+/).length).toBeLessThanOrEqual(
      ANSWER_MAX_WORDS,
    );
  });

  it("fails loudly for a guide with no data file", async () => {
    await expect(getGuide("no-such-guide")).rejects.toThrow(
      "public/data/guides/no-such-guide.json",
    );
  });
});

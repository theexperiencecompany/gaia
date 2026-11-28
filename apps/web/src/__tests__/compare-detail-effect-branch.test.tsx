import type * as NextIntlServer from "next-intl/server";
import type { ReactElement, ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

/**
 * The two programmatic detail templates decide their `?effect=1` preview in
 * the route: the record is loaded first, a missing slug calls `notFound()`,
 * and only then is the query read and the Effect branch rendered. This test
 * drives the real page functions over the real JSON entries (English copy
 * from the message files), then a missing slug, then the React fallback.
 */

vi.mock("next-intl/server", async (importOriginal) =>
  (await import("./helpers/nextIntlServer")).mockNextIntlServer(
    importOriginal<typeof NextIntlServer>,
  ),
);

const { notFound } = vi.hoisted(() => ({
  notFound: vi.fn(() => {
    const error = new Error("NEXT_NOT_FOUND") as Error & { digest: string };
    error.digest = "NEXT_NOT_FOUND";
    throw error;
  }),
}));

vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  notFound,
}));

vi.mock("@/features/integrations/lib/serverMarketplaceApi", () => ({
  getMarketplacePath: async (slug: string) =>
    slug === "motion" ? "/marketplace/motion" : null,
}));

vi.mock("@/components/effect/EffectMarketingBranch", () => ({
  EffectMarketingCompareDetailBranch: "EffectMarketingCompareDetailBranch",
  EffectMarketingAlternativeDetailBranch:
    "EffectMarketingAlternativeDetailBranch",
}));

import AlternativePage from "@/app/[locale]/(landing)/alternative-to/[slug]/page";
import ComparisonPage from "@/app/[locale]/(landing)/compare/[slug]/page";

type PageElement = ReactElement<{ children: ReactNode }>;

type Branch<Content> = ReactElement<{ content: Content }>;

const findBranch = <Content,>(
  tree: PageElement,
  type: string,
): Branch<Content> => {
  const children = Array.isArray(tree.props.children)
    ? tree.props.children
    : [tree.props.children];
  const branch = children.find(
    (child) => (child as ReactElement).type === type,
  );
  if (!branch) {
    throw new Error(`no ${type} in the rendered tree`);
  }
  return branch as Branch<Content>;
};

const renderCompare = (slug: string, effect?: string, locale = "en") =>
  ComparisonPage({
    params: Promise.resolve({ locale, slug }),
    searchParams: Promise.resolve(effect === undefined ? {} : { effect }),
  }) as unknown as Promise<PageElement>;

const renderAlternative = (slug: string, effect?: string, locale = "en") =>
  AlternativePage({
    params: Promise.resolve({ locale, slug }),
    searchParams: Promise.resolve(effect === undefined ? {} : { effect }),
  }) as unknown as Promise<PageElement>;

describe("/compare/[slug] effect branch", () => {
  it("renders the ported detail from the real comparison entry", async () => {
    const content = findBranch<Record<string, never>>(
      await renderCompare("activepieces", "1"),
      "EffectMarketingCompareDetailBranch",
    ).props.content as unknown as {
      breadcrumbs: { label: string; href: string | null }[];
      heading: string;
      description: string;
      comparison: {
        heading: string;
        columns: Record<string, string>;
        rows: readonly unknown[];
      };
      advantages: { gaiaHeading: string; competitorHeading: string };
      faq: { heading: string; faqs: readonly unknown[] };
      alternativeLink: unknown;
      relatedComparisons: { items: { href: string }[] } | null;
      relatedPersonas: { items: { href: string }[] } | null;
      docs: { guides: readonly unknown[] };
      explore: { heading: string; items: { href: string }[] };
    };

    expect(content.breadcrumbs).toEqual([
      { label: "Home", href: "/" },
      { label: "Comparisons", href: "/compare" },
      { label: "GAIA vs Activepieces", href: null },
    ]);
    expect(content.heading).toBe("GAIA vs Activepieces");
    expect(content.description).toContain("Activepieces");
    expect(content.comparison.heading).toBe("Feature Comparison");
    expect(content.comparison.columns).toEqual({
      feature: "Feature",
      gaia: "GAIA",
      competitor: "Activepieces",
    });
    expect(content.comparison.rows).toHaveLength(11);
    expect(content.advantages.gaiaHeading).toBe("Why Choose GAIA");
    expect(content.advantages.competitorHeading).toBe(
      "Where Activepieces Excels",
    );
    expect(content.faq.heading).toBe("Frequently Asked Questions");
    expect(content.faq.faqs).toHaveLength(3);
    // No alternative page for activepieces, so the cross-link is absent.
    expect(content.alternativeLink).toBeNull();
    expect(content.relatedComparisons?.items.length).toBeGreaterThan(0);
    expect(content.relatedPersonas?.items.map((item) => item.href)).toEqual([
      "/for/agency-owners",
      "/for/startup-founders",
    ]);
    expect(content.docs.guides.length).toBeGreaterThan(0);
    expect(content.explore.heading).toBe("Explore More");
    expect(content.explore.items.map((item) => item.href)).toEqual([
      "/learn",
      "/for",
    ]);
  });

  it("404s a missing comparison before reading the query", async () => {
    notFound.mockClear();

    await expect(renderCompare("no-such-tool", "1")).rejects.toMatchObject({
      digest: "NEXT_NOT_FOUND",
    });
    expect(notFound).toHaveBeenCalledOnce();
  });

  it("localizes every internal href inside the translated families", async () => {
    const content = findBranch<{
      breadcrumbs: { href: string | null }[];
      relatedPersonas: { items: { href: string }[] } | null;
      explore: { items: { href: string }[] };
    }>(
      await renderCompare("activepieces", "1", "de"),
      "EffectMarketingCompareDetailBranch",
    ).props.content;

    expect(content.breadcrumbs[1]?.href).toBe("/de/compare");
    expect(content.relatedPersonas?.items[0]?.href).toBe(
      "/de/for/agency-owners",
    );
    expect(content.explore.items.map((item) => item.href)).toEqual([
      "/de/learn",
      "/de/for",
    ]);
  });

  it("keeps the React branch when the preview flag is absent", async () => {
    const tree = await renderCompare("activepieces");
    const children = Array.isArray(tree.props.children)
      ? tree.props.children
      : [tree.props.children];

    expect(
      children.some(
        (child) =>
          (child as ReactElement).type === "EffectMarketingCompareDetailBranch",
      ),
    ).toBe(false);
  });
});

describe("/alternative-to/[slug] effect branch", () => {
  it("renders the ported detail from the real alternative entry", async () => {
    const content = findBranch<Record<string, never>>(
      await renderAlternative("motion", "1"),
      "EffectMarketingAlternativeDetailBranch",
    ).props.content as unknown as {
      breadcrumbs: { label: string; href: string | null }[];
      heading: string;
      tagline: string;
      painPoints: { items: readonly unknown[] };
      fit: { heading: string; subtitle: string; score: number };
      comparison: {
        heading: string;
        columns: Record<string, string>;
        rows: readonly unknown[];
      } | null;
      migration: { heading: string; steps: readonly unknown[] };
      faq: { faqs: readonly unknown[] };
      connect: { heading: string; href: string } | null;
      relatedAlternatives: { items: { href: string }[] } | null;
      relatedComparisons: { items: { href: string }[] } | null;
      docs: { guides: readonly unknown[] };
      comparisonLink: { prefix: string; label: string; href: string } | null;
      explore: { items: { href: string }[] };
    };

    expect(content.breadcrumbs).toEqual([
      { label: "Home", href: "/" },
      { label: "Alternatives", href: "/alternative-to" },
      { label: "Best Motion Alternative", href: null },
    ]);
    expect(content.heading).toBe("Best Motion Alternative in 2026");
    expect(content.tagline).toContain("AI calendar app");
    expect(content.painPoints.items).toHaveLength(5);
    expect(content.fit).toEqual({
      heading: "How well does GAIA replace Motion?",
      subtitle: "Honest fit score based on feature overlap",
      score: 4,
    });
    expect(content.comparison?.heading).toBe(
      "GAIA vs Motion: Feature Comparison",
    );
    expect(content.comparison?.rows).toHaveLength(8);
    expect(content.migration.heading).toBe(
      "How to migrate from Motion to GAIA",
    );
    expect(content.migration.steps).toHaveLength(4);
    expect(content.faq.faqs).toHaveLength(7);
    // Motion has a comparison page and a marketplace entry: both trailers and
    // the "Connect" card render.
    expect(content.connect).toEqual({
      heading: "Connect Motion to GAIA",
      description:
        "Use Motion with your AI assistant: connect it in under two minutes, then automate Motion workflows in plain English.",
      href: "/marketplace/motion",
      label: "Connect Motion",
    });
    expect(content.comparisonLink).toEqual({
      prefix: "Want a side-by-side feature comparison?",
      label: "See GAIA vs Motion \u2192",
      href: "/compare/motion",
    });
    expect(content.relatedAlternatives?.items.length).toBeGreaterThan(0);
    expect(content.relatedComparisons?.items.length).toBeGreaterThan(0);
    expect(content.docs.guides.length).toBeGreaterThan(0);
    expect(content.explore.items.map((item) => item.href)).toEqual([
      "/compare",
      "/for",
    ]);
  });

  it("404s a missing alternative", async () => {
    notFound.mockClear();

    await expect(renderAlternative("no-such-tool", "1")).rejects.toMatchObject({
      digest: "NEXT_NOT_FOUND",
    });
    expect(notFound).toHaveBeenCalledOnce();
  });

  it("keeps the React branch when the preview flag is absent", async () => {
    const tree = await renderAlternative("motion");
    const children = Array.isArray(tree.props.children)
      ? tree.props.children
      : [tree.props.children];

    expect(
      children.some(
        (child) =>
          (child as ReactElement).type ===
          "EffectMarketingAlternativeDetailBranch",
      ),
    ).toBe(false);
  });
});

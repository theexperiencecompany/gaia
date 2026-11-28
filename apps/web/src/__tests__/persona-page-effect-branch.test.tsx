import type { ReactElement } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const {
  getTranslatedPersona,
  getRelatedPersonas,
  resolvePersonaIntegrations,
  getTranslatedComparison,
} = vi.hoisted(() => ({
  getTranslatedPersona: vi.fn(),
  getRelatedPersonas: vi.fn(),
  resolvePersonaIntegrations: vi.fn(),
  getTranslatedComparison: vi.fn(),
}));

vi.mock("next-intl/server", () => ({
  getTranslations: async () => (key: string) => key,
  setRequestLocale: () => undefined,
}));

vi.mock("@/features/personas/data/getTranslatedPersona", () => ({
  getTranslatedPersona,
  getRelatedPersonas,
}));

vi.mock("@/features/personas/data/personaIntegrations", () => ({
  resolvePersonaIntegrations,
}));

vi.mock("@/features/comparisons/data/getTranslatedComparison", () => ({
  getTranslatedComparison,
}));

vi.mock("@/components/effect/EffectMarketingBranch", () => ({
  EffectMarketingPersonaDetailBranch: "EffectMarketingPersonaDetailBranch",
}));

import PersonaPage from "@/app/[locale]/(landing)/for/[persona]/page";

const persona = {
  slug: "consultants",
  title: "AI Assistant for Consultants",
  role: "Consultants",
  metaTitle: "Consultant title",
  metaDescription: "GAIA connects your client tools.",
  keywords: [],
  intro: "Consulting runs on context switching.",
  painPoints: ["Manual status reports."],
  howGaiaHelps: [{ title: "Client reports", description: "Draft the update." }],
  relevantIntegrations: ["gmail"],
  faqs: [{ question: "Does GAIA work with my CRM?", answer: "Yes." }],
  relatedComparisons: ["notion", "notion"],
};

describe("persona effect branch", () => {
  beforeEach(() => {
    getTranslatedPersona.mockReset().mockResolvedValue(persona);
    getRelatedPersonas.mockReset().mockResolvedValue([
      {
        slug: "startup-founders",
        role: "Startup Founders",
        metaDescription: "",
      },
    ]);
    resolvePersonaIntegrations.mockReset().mockResolvedValue([
      {
        slug: "gmail",
        integrationId: "gmail",
        name: "Gmail",
        iconUrl: null,
      },
    ]);
    getTranslatedComparison.mockReset().mockResolvedValue({
      slug: "notion",
      name: "Notion",
      tagline: "A workspace that waits.",
    });
  });

  it("renders the Effect branch with the resolved persona", async () => {
    const page = (await PersonaPage({
      params: Promise.resolve({ locale: "en", persona: "consultants" }),
      searchParams: Promise.resolve({ effect: "1" }),
    })) as ReactElement<{ children: ReactElement[] }>;

    const branch = page.props.children.find(
      (child) => child.type === "EffectMarketingPersonaDetailBranch",
    ) as ReactElement<{ content: Record<string, unknown> }>;
    expect(branch).toBeDefined();
    const content = branch.props.content;
    expect(content.heading).toBe("personas.ai_assistant_for");
    expect(content.faqHeading).toBe("common.faq");
    expect(content.integrations).toEqual([
      { slug: "gmail", id: "gmail", name: "Gmail", iconUrl: null },
    ]);
    // Duplicate comparison slugs collapse to one canonical card.
    expect(content.comparisons).toEqual([
      {
        href: "/compare/notion",
        title: "comparisons.gaia_vs",
        tagline: "A workspace that waits.",
      },
    ]);
    expect(content.related).toEqual([
      {
        href: "/for/startup-founders",
        label: "personas.ai_assistant_for",
      },
    ]);
  });

  it("404s before either branch when the slug does not resolve", async () => {
    getTranslatedPersona.mockResolvedValue(undefined);

    const render = PersonaPage({
      params: Promise.resolve({ locale: "en", persona: "gone-404" }),
      searchParams: Promise.resolve({ effect: "1" }),
    });

    await expect(render).rejects.toMatchObject({
      digest: expect.stringMatching(/404|NOT_FOUND/),
    });
  });

  it("keeps the React branch when the flag is absent", async () => {
    const page = (await PersonaPage({
      params: Promise.resolve({ locale: "en", persona: "consultants" }),
      searchParams: Promise.resolve({}),
    })) as ReactElement<{ children: ReactElement[] }>;

    expect(
      page.props.children.some(
        (child) => child.type === "EffectMarketingPersonaDetailBranch",
      ),
    ).toBe(false);
  });
});

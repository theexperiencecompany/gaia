/**
 * Markdown renderers for the data-driven marketing pages, one per URL family.
 *
 * Each reads the same data getter and English messages its HTML page renders,
 * so the markdown variant cannot drift from the page. English only: the
 * markdown variant describes the canonical (default-locale) page.
 */

import { createTranslator } from "next-intl";

import {
  type AlternativeData,
  getAllAlternativeSlugs,
  getAlternative,
} from "@/features/alternatives/data/alternativesData";
import {
  type ComparisonData,
  getAllComparisonSlugs,
  getComparison,
} from "@/features/comparisons/data/comparisonsData";
import {
  type GlossaryTerm,
  getAllGlossaryTermSlugs,
  getGlossaryTerm,
  isComparedProduct,
} from "@/features/glossary/data/glossaryData";
import { getAllGuideSlugs, getGuide } from "@/features/guides/data/guidesData";
import type { GuideData } from "@/features/guides/data/guidesData.types";
import {
  getAllComboSlugs,
  getCombo,
  type IntegrationCombo,
} from "@/features/integrations/data/combosData";
import {
  FEATURES,
  type FeatureData,
} from "@/features/landing/data/featuresData";
import {
  FEATURED_PERSONAS,
  type FeaturedPersona,
} from "@/features/personas/data/featuredPersonas";
import {
  getAllPersonaSlugs,
  getPersona,
  type PersonaData,
} from "@/features/personas/data/personasData";
import { defaultLocale } from "@/i18n/config";
import { type BlogContentPost, getAllBlogSlugs, getBlogPost } from "@/lib/blog";
import { siteConfig } from "@/lib/seo";
import messages from "@/messages/en.json";

import {
  bulletList,
  document,
  faqSection,
  link,
  numberedList,
  oneLine,
  table,
} from "./markdown";

/** A site-relative marketing link as an absolute URL, so markdown readers can follow it. */
function absoluteUrl(href: string): string {
  return href.startsWith("http") ? href : `${siteConfig.url}${href}`;
}

const t = createTranslator({ locale: defaultLocale, messages });

interface MarkdownFamily<T> {
  /** The live page set; consolidated victims are absent from it. */
  slugs: () => Promise<string[]>;
  load: (slug: string) => Promise<T | undefined>;
  render: (data: T) => string;
}

/** Markdown for one slug of a family, or undefined when the slug is not a live page. */
type FamilyRenderer = (slug: string) => Promise<string | undefined>;

function markdownFamily<T>(family: MarkdownFamily<T>): FamilyRenderer {
  return async (slug) => {
    if (!(await family.slugs()).includes(slug)) return undefined;
    const data = await family.load(slug);
    if (!data) {
      throw new Error(`Listed slug has no data file: ${slug}`);
    }
    return family.render(data);
  };
}

const compare = markdownFamily<ComparisonData>({
  slugs: getAllComparisonSlugs,
  load: getComparison,
  render: (data) =>
    document([
      `# ${t("comparisons.gaia_vs", { name: data.name })}`,
      data.description,
      data.intro,
      `## ${t("comparisons.feature_comparison")}`,
      table(
        [
          t("comparisons.feature_column"),
          t("comparisons.gaia_column"),
          data.name,
        ],
        data.rows.map((row) => [row.feature, row.gaia, row.competitor]),
      ),
      `## ${t("comparisons.why_choose_gaia")}`,
      bulletList(data.gaiaAdvantages),
      `## ${t("comparisons.where_excels", { name: data.name })}`,
      bulletList(data.competitorAdvantages),
      `## ${t("comparisons.the_verdict")}`,
      data.verdict,
      faqSection(t("common.faq"), data.faqs),
    ]),
});

const alternativeTo = markdownFamily<AlternativeData>({
  slugs: getAllAlternativeSlugs,
  load: getAlternative,
  render: (data) =>
    document([
      `# ${t("alternatives.best_alternative_year", { name: data.name })}`,
      data.tagline,
      data.whyPeopleLook,
      `## ${t("alternatives.why_people_look", { name: data.name })}`,
      bulletList(data.painPoints),
      `## ${t("alternatives.how_well_replace", { name: data.name })}`,
      `${t("alternatives.honest_fit_score")}: ${data.gaiaFitScore}/5`,
      `## ${t("alternatives.what_gaia_replaces", { name: data.name })}`,
      bulletList(data.gaiaReplaces),
      ...(data.comparisonRows && data.comparisonRows.length > 0
        ? [
            `## ${t("alternatives.feature_comparison", { name: data.name })}`,
            table(
              [
                t("alternatives.feature_column"),
                t("alternatives.gaia_column"),
                data.name,
              ],
              data.comparisonRows.map((row) => [
                row.feature,
                row.gaia,
                row.competitor,
              ]),
            ),
          ]
        : []),
      `## ${t("alternatives.where_gaia_further")}`,
      bulletList(data.gaiaAdvantages),
      `## ${t("alternatives.how_to_migrate", { name: data.name })}`,
      numberedList(data.migrationSteps),
      faqSection(t("common.faq"), data.faqs),
    ]),
});

interface GlossaryTermWithGuide extends GlossaryTerm {
  readonly guide?: GuideData;
}

const learn = markdownFamily<GlossaryTermWithGuide>({
  slugs: getAllGlossaryTermSlugs,
  load: async (slug) => {
    const term = await getGlossaryTerm(slug);
    if (!term?.relatedGuide) return term;
    return { ...term, guide: await getGuide(term.relatedGuide) };
  },
  render: (data) =>
    document([
      `# ${data.term}`,
      data.definition,
      `## ${t("glossary.understanding")} ${data.term}`,
      data.extendedDescription,
      isComparedProduct(data)
        ? `## ${t("glossary.gaia_vs", { name: data.term })}`
        : `## ${t("glossary.how_gaia_uses")} ${data.term}`,
      data.howGaiaUsesIt,
      ...(data.guide && data.relatedGuide
        ? [
            `${link(data.guide.heading, absoluteUrl(["", data.relatedGuide].join("/")))}: ${oneLine(data.guide.metaDescription)}`,
          ]
        : []),
      faqSection(t("common.faq"), data.faqs),
    ]),
});

const automate = markdownFamily<IntegrationCombo>({
  slugs: getAllComboSlugs,
  load: getCombo,
  render: (data) => {
    const tools = { toolA: data.toolA, toolB: data.toolB };
    return document([
      `# ${t("automate.automate_with_gaia", tools)}`,
      data.tagline,
      data.intro,
      `## ${data.useCases.length} ${t("automate.things_you_can_automate")}`,
      t("automate.everything_gaia_can_do", tools),
      ...data.useCases.map(
        (useCase) => `### ${oneLine(useCase.title)}\n\n${useCase.description}`,
      ),
      `## ${t("automate.how_to_set_it_up")}`,
      t("automate.connect_in_steps", tools),
      ...data.howItWorks.map(
        (step, index) =>
          `### ${index + 1}. ${oneLine(step.step)}\n\n${step.description}`,
      ),
      faqSection(t("common.faq"), data.faqs),
    ]);
  },
});

const blog = markdownFamily<BlogContentPost>({
  slugs: getAllBlogSlugs,
  load: async (slug) => (await getBlogPost(slug)) ?? undefined,
  render: (post) =>
    document([
      `# ${post.title}`,
      [
        `By ${post.authors.map((author) => author.name).join(", ")}`,
        `Published ${post.date}`,
        ...(post.updated ? [`Updated ${post.updated}`] : []),
        post.category,
      ].join(" · "),
      post.content,
    ]),
});

/** A role page: its bespoke English copy where it has one, else the persona data. */
type PersonaPage =
  | { readonly kind: "featured"; readonly page: FeaturedPersona }
  | { readonly kind: "data"; readonly page: PersonaData };

const persona = markdownFamily<PersonaPage>({
  slugs: getAllPersonaSlugs,
  load: async (slug) => {
    const featured = FEATURED_PERSONAS[slug];
    if (featured) return { kind: "featured", page: featured };
    const data = await getPersona(slug);
    return data && { kind: "data", page: data };
  },
  render: ({ kind, page }) =>
    kind === "featured"
      ? document([
          `# ${oneLine(page.breadcrumbName)}`,
          page.schemaDescription,
          faqSection("FAQ", page.faqs),
        ])
      : document([
          `# ${oneLine(page.title)}`,
          page.intro,
          "## Common challenges",
          bulletList(page.painPoints),
          "## How GAIA helps",
          ...page.howGaiaHelps.map(
            (item) => `### ${oneLine(item.title)}\n\n${item.description}`,
          ),
          faqSection("FAQ", page.faqs),
        ]),
});

const feature = markdownFamily<FeatureData>({
  slugs: () => Promise.resolve(FEATURES.map((item) => item.slug)),
  load: (slug) => Promise.resolve(FEATURES.find((item) => item.slug === slug)),
  render: (data) =>
    document([
      `# ${oneLine(data.headline)}`,
      data.subheadline,
      "## Benefits",
      ...data.benefits.map(
        (benefit) => `### ${oneLine(benefit.title)}\n\n${benefit.description}`,
      ),
      ...(data.howItWorks
        ? [
            "## How it works",
            numberedList(
              data.howItWorks.map(
                (step) =>
                  `${oneLine(step.title)}: ${oneLine(step.description)}`,
              ),
            ),
          ]
        : []),
      ...(data.useCases
        ? [
            "## Use cases",
            ...data.useCases.map(
              (useCase) =>
                `### ${oneLine(useCase.title)}\n\n${useCase.description}`,
            ),
          ]
        : []),
      ...(data.faqs ? [faqSection("FAQ", data.faqs)] : []),
    ]),
});

/** Guide pages live at the site root (`/<slug>`), not under a family prefix. */
export async function renderGuideMarkdown(
  slug: string,
): Promise<string | undefined> {
  if (!(await getAllGuideSlugs()).includes(slug)) return undefined;
  const data: GuideData = await getGuide(slug);
  return document([
    `# ${oneLine(data.heading)}`,
    data.answer,
    ...data.sections.flatMap((section) => [
      `## ${oneLine(section.heading)}`,
      section.paragraphs.join("\n\n"),
      ...(section.bullets && section.bullets.length > 0
        ? [bulletList(section.bullets)]
        : []),
    ]),
    ...(data.steps
      ? [
          `## ${oneLine(data.steps.heading)}`,
          numberedList(
            data.steps.items.map(
              (step) => `${oneLine(step.name)}: ${oneLine(step.text)}`,
            ),
          ),
        ]
      : []),
    ...(data.limits
      ? [`## ${oneLine(data.limits.heading)}`, bulletList(data.limits.items)]
      : []),
    faqSection(t("common.faq"), data.faqs),
    "## Keep reading",
    bulletList(
      data.related.map(
        (related) =>
          `${link(related.label, absoluteUrl(related.href))}: ${oneLine(related.description)}`,
      ),
    ),
  ]);
}

/** URL family (the first path segment) to its renderer. Root pages live in staticPages.ts. */
const FAMILIES: Readonly<Record<string, FamilyRenderer>> = {
  compare,
  "alternative-to": alternativeTo,
  learn,
  automate,
  blog,
  for: persona,
  features: feature,
};

/** The URL families that have markdown variants. */
export const MARKDOWN_FAMILY_NAMES = Object.keys(FAMILIES);

/** Markdown for `/<family>/<slug>`, or undefined when that page has no variant. */
export async function renderFamilyPage(
  familyName: string,
  slug: string,
): Promise<string | undefined> {
  const render = Object.hasOwn(FAMILIES, familyName)
    ? FAMILIES[familyName]
    : undefined;
  return render ? render(slug) : undefined;
}

import { Chip } from "@heroui/chip";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import type { ComponentType } from "react";
import { EffectMarketingPersonaDetailBranch } from "@/components/effect/EffectMarketingBranch";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { RelatedComparisonsGrid } from "@/components/seo/RelatedComparisonsGrid";
import { SiteLink } from "@/components/seo/SiteLink";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { getTranslatedComparison } from "@/features/comparisons/data/getTranslatedComparison";
import type { CommunityIntegration } from "@/features/integrations/types";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import {
  AGENCY_FAQS,
  EM_FAQS,
  FOUNDERS_FAQS,
  PM_FAQS,
  SALES_FAQS,
  SOFTWARE_DEV_FAQS,
} from "@/features/landing/data/personaFaqs";
import {
  getRelatedPersonas,
  getTranslatedPersona,
} from "@/features/personas/data/getTranslatedPersona";
import { resolvePersonaIntegrations } from "@/features/personas/data/personaIntegrations";
import { getAllPersonaSlugs } from "@/features/personas/data/personasData";
import { defaultLocale } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { canonicalHref } from "@/lib/canonicalLinks";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly persona: string;
  }>;
  /** Next always passes it; keep it optional for direct page calls. */
  readonly searchParams?: Promise<{ effect?: string }>;
}

interface PersonaConfig {
  metaTitle: string;
  metaDescription: string;
  schemaDescription: string;
  keywords: string[];
  breadcrumbName: string;
  faqs: { question: string; answer: string }[];
  getClient: () => Promise<{ default: ComponentType }>;
}

const SPECIAL_PERSONA_CONFIGS: Record<string, PersonaConfig> = {
  "startup-founders": {
    metaTitle: "GAIA for Startup Founders: Your AI Chief of Staff",
    metaDescription:
      "GAIA connects to your email, Slack, calendar, CRM, and GitHub, then handles the operational work so you can focus on building. Save 8 to 12 hours a week.",
    schemaDescription:
      "GAIA connects to your email, Slack, calendar, CRM, GitHub, and the rest of your tools, then handles the operational work so you can focus on building.",
    keywords: [
      "AI for founders",
      "startup AI assistant",
      "AI chief of staff",
      "founder productivity",
      "investor update automation",
      "workflow automation for startups",
      "startup operations",
      "AI CRM assistant",
      "AI that writes investor updates automatically",
      "proactive AI assistant for startup founders",
      "automate morning briefing for founders",
      "startup operations automation without hiring",
      "best AI assistant for solo founders",
      "AI that monitors Slack for founders",
      "replace EA with AI startup",
      "AI for managing SaaS tool overload",
      "how to automate investor relations startup",
      "founder daily briefing automation",
      "AI personal assistant for entrepreneurs",
    ],
    breadcrumbName: "AI Assistant for Startup Founders",
    faqs: FOUNDERS_FAQS,
    getClient: () => import("@/app/[locale]/(landing)/founders/FoundersClient"),
  },
  "software-developers": {
    metaTitle: "GAIA for Developers: AI Standups & GitHub Automation",
    metaDescription:
      "GAIA connects to GitHub, Linear, and Slack, then writes your standup, triages your PRs, and monitors production so you stay in deep work longer.",
    schemaDescription:
      "GAIA connects to GitHub, Linear, and Slack, then writes your standup, triages your PRs, and monitors production so you stay in deep work longer.",
    keywords: [
      "AI assistant for developers",
      "developer productivity tool",
      "GitHub automation",
      "automated standup generator",
      "Linear AI integration",
      "PR review automation",
      "coding workflow AI",
      "developer daily briefing",
      "AI standup generator for developers",
      "automate GitHub PR triage",
      "daily briefing for software engineers",
      "reduce context switching developer AI",
      "GitHub Linear Slack AI integration",
      "developer workflow automation 2025",
      "AI that writes standup reports automatically",
      "production incident monitoring AI developer",
      "deep work AI assistant developer",
    ],
    breadcrumbName: "AI Assistant for Software Developers",
    faqs: SOFTWARE_DEV_FAQS,
    getClient: () =>
      import("@/app/[locale]/(landing)/software-developers/SoftwareDevClient"),
  },
  "sales-professionals": {
    metaTitle: "GAIA for Sales: AI CRM Monitor & Follow-Up Automation",
    metaDescription:
      "GAIA monitors your HubSpot pipeline, drafts follow-ups before deals go cold, and preps you for every call automatically. Spend more time selling.",
    schemaDescription:
      "GAIA monitors your HubSpot pipeline, drafts follow-ups before deals go cold, and preps you for every call automatically.",
    keywords: [
      "AI assistant for sales",
      "CRM automation AI",
      "sales follow-up automation",
      "HubSpot AI integration",
      "sales meeting prep tool",
      "pipeline management AI",
      "deal intelligence tool",
      "sales productivity automation",
      "AI that monitors HubSpot pipeline automatically",
      "prevent deals going cold AI",
      "automate sales follow-up emails AI",
      "AI sales meeting prep tool",
      "CRM AI assistant for sales reps",
      "sales pipeline monitoring automation",
      "HubSpot proactive AI assistant",
      "AI for closing more deals",
      "automatic CRM logging AI",
    ],
    breadcrumbName: "AI Assistant for Sales Professionals",
    faqs: SALES_FAQS,
    getClient: () =>
      import("@/app/[locale]/(landing)/sales-professionals/SalesClient"),
  },
  "product-managers": {
    metaTitle: "GAIA for Product Managers: Auto Stakeholder Updates",
    metaDescription:
      "GAIA connects Linear, GitHub, Slack, and Notion, then handles stakeholder updates, feature triage, and sprint reporting so you can focus on product strategy.",
    schemaDescription:
      "GAIA connects Linear, GitHub, Slack, and Notion, then handles stakeholder updates, feature triage, and sprint reporting so you can focus on product strategy.",
    keywords: [
      "AI assistant for product managers",
      "PM productivity tool",
      "stakeholder update automation",
      "Linear AI integration",
      "feature request triage AI",
      "sprint reporting automation",
      "product brief generator",
      "roadmap management AI",
      "AI that writes stakeholder updates automatically",
      "automate sprint reports product manager",
      "feature request triage AI tool",
      "Linear GitHub AI integration PM",
      "sprint reporting automation 2025",
      "AI for product planning",
      "product manager workflow automation",
      "automated product brief generator",
    ],
    breadcrumbName: "AI Assistant for Product Managers",
    faqs: PM_FAQS,
    getClient: () =>
      import("@/app/[locale]/(landing)/product-managers/ProductManagerClient"),
  },
  "engineering-managers": {
    metaTitle: "GAIA for Engineering Managers: 1:1 Prep & Sprint Reports",
    metaDescription:
      "GAIA monitors GitHub, Linear, and Slack so you don't have to. It preps your 1:1s, builds sprint reports, and surfaces blockers automatically.",
    schemaDescription:
      "GAIA monitors GitHub, Linear, and Slack so you don't have to. It preps your 1:1s, builds sprint reports, and surfaces blockers automatically.",
    keywords: [
      "AI assistant for engineering managers",
      "EM productivity tool",
      "sprint reporting automation",
      "1:1 preparation AI",
      "GitHub team analytics",
      "PR cycle time tracking",
      "engineering leadership tool",
      "team velocity monitoring",
      "AI for engineering manager 1:1 prep",
      "automated sprint reporting engineering manager",
      "PR cycle time monitoring AI",
      "team velocity tracking automation",
      "GitHub analytics for engineering managers",
      "engineering team blocker detection AI",
      "AI for technical leadership",
      "engineering manager workflow automation",
    ],
    breadcrumbName: "AI Assistant for Engineering Managers",
    faqs: EM_FAQS,
    getClient: () =>
      import(
        "@/app/[locale]/(landing)/engineering-managers/EngineeringManagerClient"
      ),
  },
  "agency-owners": {
    metaTitle: "GAIA for Agency Owners: Automate Client Reports",
    metaDescription:
      "GAIA monitors every client project, writes your weekly status reports, and keeps your pipeline active automatically. Scale your agency without scaling your overhead.",
    schemaDescription:
      "GAIA monitors every client project, writes your weekly status reports, and keeps your pipeline active automatically.",
    keywords: [
      "AI assistant for agency owners",
      "agency management automation",
      "client reporting automation",
      "ClickUp AI integration",
      "Asana AI assistant",
      "agency portfolio management",
      "automated client reports",
      "digital agency productivity tool",
      "AI for digital agency client reporting",
      "automate agency status reports AI",
      "ClickUp Asana AI assistant agency",
      "client portfolio management AI",
      "scale agency without hiring AI",
      "automated client status updates agency",
      "AI for managing multiple clients",
      "agency project management automation",
    ],
    breadcrumbName: "AI Assistant for Agency Owners",
    faqs: AGENCY_FAQS,
    getClient: () =>
      import("@/app/[locale]/(landing)/agency-owners/AgencyClient"),
  },
};

/** The bespoke English page for a featured role; other locales render the translated persona data instead. */
function specialPersonaConfig(
  persona: string,
  locale: string,
): PersonaConfig | undefined {
  return locale === defaultLocale
    ? SPECIAL_PERSONA_CONFIGS[persona]
    : undefined;
}

async function allStaticParams() {
  const slugs = await getAllPersonaSlugs();
  return slugs.map((persona) => ({ persona }));
}

export function generateStaticParams() {
  return prerenderedMarketingParams(allStaticParams);
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale, persona } = await params;

  const config = specialPersonaConfig(persona, locale);
  if (config) {
    return generateLocalizedPageMetadata({
      title: config.metaTitle,
      description: config.metaDescription,
      path: `/for/${persona}`,
      keywords: config.keywords,
      locale,
    });
  }

  const data = await getTranslatedPersona(persona);

  if (!data) {
    return { title: "Role Not Found" };
  }

  return generateLocalizedPageMetadata({
    title: data.metaTitle,
    description: data.metaDescription,
    path: `/for/${persona}`,
    keywords: data.keywords,
    locale,
  });
}

function IntegrationBadge({
  integration,
}: {
  readonly integration: CommunityIntegration;
}) {
  return (
    <SiteLink href={`/marketplace/${integration.slug}`}>
      <Chip
        variant="flat"
        size="md"
        className="bg-zinc-800 text-zinc-300"
        startContent={getToolCategoryIcon(
          integration.integrationId,
          { size: 16, width: 16, height: 16, showBackground: false },
          integration.iconUrl,
        )}
      >
        {integration.name}
      </Chip>
    </SiteLink>
  );
}

async function RelatedRoles({
  persona,
  locale,
}: {
  readonly persona: string;
  readonly locale: string;
}) {
  const [t, roles] = await Promise.all([
    getTranslations("personas"),
    getRelatedPersonas(persona, locale),
  ]);
  return (
    <section className="mb-16">
      <h2 className="mb-6 text-3xl font-semibold text-white">
        {t("related_roles")}
      </h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {roles.map((role) => (
          <SiteLink
            key={role.slug}
            href={`/for/${role.slug}`}
            className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
          >
            <h3 className="text-lg font-medium text-white transition-colors group-hover:text-primary">
              {t("ai_assistant_for", { role: role.role })}
            </h3>
          </SiteLink>
        ))}
      </div>
    </section>
  );
}

/**
 * `RelatedComparisonsGrid`: the comparison records behind its slugs, one card
 * per canonical href, as the async server component renders them.
 */
async function resolveComparisonCards(
  slugs: readonly string[],
  t: Awaited<ReturnType<typeof getTranslations>>,
) {
  const comparisons = await Promise.all(
    slugs.map((slug) => getTranslatedComparison(slug)),
  );
  const cards = new Map<
    string,
    { readonly href: string; readonly title: string; readonly tagline: string }
  >();
  for (const comparison of comparisons) {
    if (comparison === undefined) continue;
    const href = canonicalHref(`/compare/${comparison.slug}`);
    if (!cards.has(href)) {
      cards.set(href, {
        href,
        title: t("comparisons.gaia_vs", { name: comparison.name }),
        tagline: comparison.tagline,
      });
    }
  }
  return [...cards.values()];
}

export default async function PersonaPage({ params, searchParams }: PageProps) {
  const { locale, persona } = await params;
  const effect = (await searchParams)?.effect;
  setRequestLocale(locale);

  const config = specialPersonaConfig(persona, locale);
  if (config) {
    const breadcrumbs = [
      { name: "Home", url: siteConfig.url },
      { name: "GAIA for Every Role", url: `${siteConfig.url}/for` },
      { name: config.breadcrumbName, url: `${siteConfig.url}/for/${persona}` },
    ];
    let Client: ComponentType;
    try {
      ({ default: Client } = await config.getClient());
    } catch {
      notFound();
    }
    // Special pages render a bespoke client component but share the same
    // persona JSON: surface its relatedComparisons grid identically to the
    // generic branch. Meta/FAQs stay hardcoded above (JSON copy is dated).
    const [t, personaData] = await Promise.all([
      getTranslations(),
      getTranslatedPersona(persona),
    ]);
    return (
      <>
        <JsonLd
          data={[
            generateWebPageSchema(
              config.metaTitle,
              config.schemaDescription,
              `${siteConfig.url}/for/${persona}`,
              breadcrumbs,
            ),
            generateBreadcrumbSchema(breadcrumbs),
            generateFAQSchema(config.faqs),
            generateProductSchema(),
          ]}
        />
        <Client />
        <div className="mx-auto max-w-4xl px-6 pb-24">
          <RelatedComparisonsGrid
            heading={t("personas.tools_compare", {
              role: personaData?.role ?? "",
            })}
            slugs={personaData?.relatedComparisons ?? []}
          />
          <RelatedRoles persona={persona} locale={locale} />
        </div>
      </>
    );
  }

  const [t, data] = await Promise.all([
    getTranslations(),
    getTranslatedPersona(persona),
  ]);

  if (!data) {
    notFound();
  }

  const integrations = await resolvePersonaIntegrations(data);

  const breadcrumbs = [
    { name: "Home", url: siteConfig.url },
    { name: "GAIA for Every Role", url: `${siteConfig.url}/for` },
    {
      name: `AI Assistant for ${data.role}`,
      url: `${siteConfig.url}/for/${persona}`,
    },
  ];

  const webPageSchema = generateWebPageSchema(
    data.metaTitle,
    data.metaDescription,
    `${siteConfig.url}/for/${persona}`,
    breadcrumbs,
  );

  const breadcrumbSchema = generateBreadcrumbSchema(breadcrumbs);
  const faqSchema = generateFAQSchema(data.faqs);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    const [comparisons, relatedRoles] = await Promise.all([
      resolveComparisonCards(data.relatedComparisons ?? [], t),
      getRelatedPersonas(persona, locale),
    ]);

    return (
      <>
        <JsonLd
          data={[
            webPageSchema,
            breadcrumbSchema,
            faqSchema,
            generateProductSchema(),
          ]}
        />
        <EffectMarketingPersonaDetailBranch
          apiBaseUrl={API_BASE_URL}
          content={{
            breadcrumbs: [
              { label: t("common.home"), href: "/" },
              { label: t("personas.breadcrumb"), href: "/for" },
              {
                label: t("personas.ai_assistant_for", { role: data.role }),
                href: null,
              },
            ],
            heading: t("personas.ai_assistant_for", { role: data.role }),
            metaDescription: data.metaDescription,
            intro: data.intro,
            challengesHeading: t("personas.challenges_face", {
              role: data.role,
            }),
            painPoints: data.painPoints,
            helpsHeading: t("personas.how_gaia_helps", { role: data.role }),
            helps: data.howGaiaHelps,
            integrationsHeading: t("personas.integrations_for", {
              role: data.role,
            }),
            integrationsDescription: t("personas.integrations_desc", {
              role: data.role,
            }),
            integrations: integrations.map((integration) => ({
              slug: integration.slug,
              id: integration.integrationId,
              name: integration.name,
              iconUrl: integration.iconUrl,
            })),
            faqHeading: t("common.faq"),
            faqs: data.faqs,
            comparisonsHeading: t("personas.tools_compare", {
              role: data.role,
            }),
            comparisons,
            relatedHeading: t("personas.related_roles"),
            related: relatedRoles.map((role) => ({
              href: `/for/${role.slug}`,
              label: t("personas.ai_assistant_for", { role: role.role }),
            })),
            exploreHeading: t("common.explore_more"),
            explore: [
              {
                href: "/compare",
                title: t("personas.see_how_compares"),
                description: t("personas.see_how_compares_desc"),
              },
              {
                href: "/learn",
                title: t("personas.learn_ai_concepts"),
                description: t("personas.learn_ai_concepts_desc"),
              },
            ],
          }}
        />
      </>
    );
  }

  return (
    <>
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          faqSchema,
          generateProductSchema(),
        ]}
      />

      <article className="mx-auto max-w-4xl px-6 pt-36 pb-24">
        <PageBreadcrumbs
          className="mb-8"
          items={[
            { label: t("common.home"), href: "/" },
            { label: t("personas.breadcrumb"), href: "/for" },
            { label: t("personas.ai_assistant_for", { role: data.role }) },
          ]}
        />

        {/* Hero */}
        <header className="mb-16">
          <h1 className="mb-4 font-serif text-5xl font-normal text-white md:text-6xl">
            {t("personas.ai_assistant_for", { role: data.role })}
          </h1>
          <p className="text-xl leading-relaxed text-zinc-400">
            {data.metaDescription}
          </p>
        </header>

        {/* Introduction */}
        <section className="mb-16">
          <p className="text-lg leading-relaxed text-zinc-300">{data.intro}</p>
        </section>

        {/* Pain Points */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("personas.challenges_face", { role: data.role })}
          </h2>
          <div className="space-y-4">
            {data.painPoints.map((point) => (
              <div
                key={point}
                className="flex items-start gap-3 rounded-2xl bg-zinc-800 p-5"
              >
                <span className="mt-0.5 shrink-0 text-red-400">&#x2212;</span>
                <p className="leading-relaxed text-zinc-300">{point}</p>
              </div>
            ))}
          </div>
        </section>

        {/* How GAIA Helps */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("personas.how_gaia_helps", { role: data.role })}
          </h2>
          <div className="grid gap-6 md:grid-cols-2">
            {data.howGaiaHelps.map((feature) => (
              <div key={feature.title} className="rounded-3xl bg-zinc-800 p-6">
                <h3 className="mb-3 text-lg font-medium text-emerald-400">
                  {feature.title}
                </h3>
                <p className="leading-relaxed text-zinc-400">
                  {feature.description}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* Relevant Integrations */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("personas.integrations_for", { role: data.role })}
          </h2>
          <p className="mb-6 text-zinc-400">
            {t("personas.integrations_desc", { role: data.role })}
          </p>
          <div className="flex flex-wrap gap-3">
            {integrations.map((integration) => (
              <IntegrationBadge
                key={integration.slug}
                integration={integration}
              />
            ))}
          </div>
        </section>

        {/* FAQ */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("common.faq")}
          </h2>
          <FAQAccordion faqs={data.faqs} />
        </section>

        {/* Relevant Tool Comparisons */}
        <RelatedComparisonsGrid
          heading={t("personas.tools_compare", { role: data.role })}
          slugs={data.relatedComparisons ?? []}
        />

        <RelatedRoles persona={persona} locale={locale} />

        {/* Explore More */}
        <section className="mb-16">
          <h2 className="mb-6 text-3xl font-semibold text-white">
            {t("common.explore_more")}
          </h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <SiteLink
              href="/compare"
              className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
            >
              <h3 className="mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary">
                {t("personas.see_how_compares")}
              </h3>
              <p className="text-sm leading-relaxed text-zinc-400">
                {t("personas.see_how_compares_desc")}
              </p>
            </SiteLink>
            <SiteLink
              href="/learn"
              className="group rounded-2xl bg-zinc-800 p-5 transition-colors hover:bg-zinc-700/50"
            >
              <h3 className="mb-2 text-lg font-medium text-white transition-colors group-hover:text-primary">
                {t("personas.learn_ai_concepts")}
              </h3>
              <p className="text-sm leading-relaxed text-zinc-400">
                {t("personas.learn_ai_concepts_desc")}
              </p>
            </SiteLink>
          </div>
        </section>
      </article>
      <FinalSection />
    </>
  );
}

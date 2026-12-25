import { surfaceVariants } from "@shared/cards/surface";
import { PageGaia } from "@/components/shared/PageGaia";
import "../../../../styles/marketing.css";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getTranslations, setRequestLocale } from "next-intl/server";
import type { ComponentType } from "react";
import FAQAccordion from "@/components/seo/FAQAccordion";
import JsonLd from "@/components/seo/JsonLd";
import { PageBreadcrumbs } from "@/components/seo/PageBreadcrumbs";
import { RelatedComparisonsGrid } from "@/components/seo/RelatedComparisonsGrid";
import { SiteLink } from "@/components/seo/SiteLink";
import { IntegrationChipLink } from "@/features/integrations/components/IntegrationChipLink";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import {
  FEATURED_PERSONAS,
  type FeaturedPersona,
} from "@/features/personas/data/featuredPersonas";
import {
  getRelatedPersonas,
  getTranslatedPersona,
} from "@/features/personas/data/getTranslatedPersona";
import { resolvePersonaIntegrations } from "@/features/personas/data/personaIntegrations";
import { getAllPersonaSlugs } from "@/features/personas/data/personasData";
import { defaultLocale } from "@/i18n/config";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { prerenderedMarketingParams } from "@/lib/selfhost";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

interface PageProps {
  readonly params: Promise<{
    readonly locale: string;
    readonly persona: string;
  }>;
}

/** The bespoke client component each featured role renders in English. */
const FEATURED_PERSONA_CLIENTS: Readonly<
  Record<string, () => Promise<{ default: ComponentType }>>
> = {
  "startup-founders": () =>
    import("@/app/[locale]/(landing)/founders/FoundersClient"),
  "software-developers": () =>
    import("@/app/[locale]/(landing)/software-developers/SoftwareDevClient"),
  "sales-professionals": () =>
    import("@/app/[locale]/(landing)/sales-professionals/SalesClient"),
  "product-managers": () =>
    import("@/app/[locale]/(landing)/product-managers/ProductManagerClient"),
  "engineering-managers": () =>
    import(
      "@/app/[locale]/(landing)/engineering-managers/EngineeringManagerClient"
    ),
  "agency-owners": () =>
    import("@/app/[locale]/(landing)/agency-owners/AgencyClient"),
};

/** The bespoke English page for a featured role; other locales render the translated persona data instead. */
function specialPersonaConfig(
  persona: string,
  locale: string,
): FeaturedPersona | undefined {
  return locale === defaultLocale ? FEATURED_PERSONAS[persona] : undefined;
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
      card: { title: `GAIA for ${config.breadcrumbName}`, pose: "team" },
      markdown: true,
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
    card: { title: `GAIA for ${data.role}`, pose: "team" },
    markdown: true,
    keywords: data.keywords,
    locale,
  });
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
      <h2 className="title-section mb-6">{t("related_roles")}</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        {roles.map((role) => (
          <SiteLink
            key={role.slug}
            href={`/for/${role.slug}`}
            className={surfaceVariants({
              className:
                "rounded-[2rem] group transition-colors hover:bg-card-hover",
            })}
          >
            <h3 className="text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
              {t("ai_assistant_for", { role: role.role })}
            </h3>
          </SiteLink>
        ))}
      </div>
    </section>
  );
}

export default async function PersonaPage({ params }: PageProps) {
  const { locale, persona } = await params;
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
      ({ default: Client } = await FEATURED_PERSONA_CLIENTS[persona]());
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
          <PageGaia pose="coffee" isLeft />
          <h1 className="title-page mb-4">
            {t("personas.ai_assistant_for", { role: data.role })}
          </h1>
          <p className="text-xl leading-relaxed text-ink-muted">
            {data.metaDescription}
          </p>
        </header>

        {/* Introduction */}
        <section className="mb-16">
          <p className="text-lg leading-relaxed text-ink-body">{data.intro}</p>
        </section>

        {/* Pain Points */}
        <section className="mb-16">
          <h2 className="title-section mb-6">
            {t("personas.challenges_face", { role: data.role })}
          </h2>
          <div className="space-y-4">
            {data.painPoints.map((point) => (
              <div
                key={point}
                className={surfaceVariants({
                  className: "rounded-[2rem] flex items-start gap-3",
                })}
              >
                <span className="mt-0.5 shrink-0 text-danger">&#x2212;</span>
                <p className="leading-relaxed text-ink-body">{point}</p>
              </div>
            ))}
          </div>
        </section>

        {/* How GAIA Helps */}
        <section className="mb-16">
          <h2 className="title-section mb-6">
            {t("personas.how_gaia_helps", { role: data.role })}
          </h2>
          <div className="grid gap-6 md:grid-cols-2">
            {data.howGaiaHelps.map((feature) => (
              <div
                key={feature.title}
                className={surfaceVariants({
                  size: "lg",
                  className: "rounded-[2rem]",
                })}
              >
                <h3 className="mb-3 text-lg font-medium text-ink-strong">
                  {feature.title}
                </h3>
                <p className="leading-relaxed text-ink-muted">
                  {feature.description}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* Relevant Integrations */}
        <section className="mb-16">
          <h2 className="title-section mb-6">
            {t("personas.integrations_for", { role: data.role })}
          </h2>
          <p className="mb-6 text-ink-muted">
            {t("personas.integrations_desc", { role: data.role })}
          </p>
          <div className="flex flex-wrap gap-3">
            {integrations.map((integration) => (
              <IntegrationChipLink
                key={integration.slug}
                integration={integration}
              />
            ))}
          </div>
        </section>

        {/* FAQ */}
        <section className="mb-16">
          <h2 className="title-section mb-6">{t("common.faq")}</h2>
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
          <h2 className="title-section mb-6">{t("common.explore_more")}</h2>
          <div className="grid gap-4 sm:grid-cols-2">
            <SiteLink
              href="/compare"
              className={surfaceVariants({
                className:
                  "rounded-[2rem] group transition-colors hover:bg-card-hover",
              })}
            >
              <h3 className="mb-2 text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
                {t("personas.see_how_compares")}
              </h3>
              <p className="text-sm leading-relaxed text-ink-muted">
                {t("personas.see_how_compares_desc")}
              </p>
            </SiteLink>
            <SiteLink
              href="/learn"
              className={surfaceVariants({
                className:
                  "rounded-[2rem] group transition-colors hover:bg-card-hover",
              })}
            >
              <h3 className="mb-2 text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
                {t("personas.learn_ai_concepts")}
              </h3>
              <p className="text-sm leading-relaxed text-ink-muted">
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

import { surfaceVariants } from "@shared/cards/surface";
import { PageGaia } from "@/components/shared/PageGaia";
import "../../../styles/marketing.css";
import { CircleArrowRight02Icon } from "@icons";
import type { Metadata } from "next";
import { getTranslations, setRequestLocale } from "next-intl/server";
import JsonLd from "@/components/seo/JsonLd";
import { SiteLink } from "@/components/seo/SiteLink";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { getTranslatedPersonas } from "@/features/personas/data/getTranslatedPersona";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

interface PageProps {
  readonly params: Promise<{ readonly locale: string }>;
}

const FEATURED_SLUGS = new Set([
  "startup-founders",
  "software-developers",
  "sales-professionals",
  "product-managers",
  "engineering-managers",
  "agency-owners",
]);

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "personas" });
  return generateLocalizedPageMetadata({
    title: t("hub_meta_title"),
    description: t("hub_meta_description"),
    path: "/for",
    card: { title: t("hub_title"), pose: "team" },
    markdown: true,
    keywords: [
      "AI assistant for professionals",
      "role-based AI assistant",
      "AI productivity by role",
      "GAIA use cases by profession",
      "AI assistant for teams",
      "professional AI automation",
    ],
    locale,
  });
}

export default async function PersonasHubPage({ params }: PageProps) {
  const { locale } = await params;
  setRequestLocale(locale);
  const [t, personas] = await Promise.all([
    getTranslations({ locale, namespace: "personas" }),
    getTranslatedPersonas(locale),
  ]);

  const webPageSchema = generateWebPageSchema(
    t("hub_title"),
    t("hub_subtitle"),
    `${siteConfig.url}/for`,
    [
      { name: "Home", url: siteConfig.url },
      { name: t("hub_title"), url: `${siteConfig.url}/for` },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: t("hub_title"), url: `${siteConfig.url}/for` },
  ]);

  const itemListSchema = generateItemListSchema(
    personas.map((p) => ({
      name: p.title,
      url: `${siteConfig.url}/for/${p.slug}`,
    })),
  );

  const featuredPersonas = personas.filter((p) => FEATURED_SLUGS.has(p.slug));
  const otherPersonas = personas.filter((p) => !FEATURED_SLUGS.has(p.slug));

  return (
    <>
      <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />

      <div className="mx-auto max-w-5xl px-6 pt-36 pb-24">
        <header className="mb-16 text-center">
          <PageGaia pose="team" />
          <h1 className="title-page mb-4">{t("hub_title")}</h1>
          <p className="mx-auto max-w-2xl text-xl text-ink-muted">
            {t("hub_subtitle")}
          </p>
        </header>

        {/* Featured Experiences */}
        <section className="mb-16">
          <p className="mb-4 text-[15px] font-medium text-ink-muted">
            {t("featured_experiences")}
          </p>

          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
            {featuredPersonas.map((persona) => (
              <SiteLink
                key={persona.slug}
                href={`/for/${persona.slug}`}
                className={surfaceVariants({
                  size: "lg",
                  className:
                    "rounded-[2rem] flex flex-col gap-3 transition-colors hover:bg-card-hover",
                })}
              >
                <h2 className="title-part">{persona.role}</h2>
                <p className="flex-1 text-sm leading-relaxed text-ink-body">
                  {persona.metaDescription}
                </p>
                <span className="mt-1 flex items-center gap-1.5 text-sm font-medium text-ink">
                  {t("see_full_experience")}
                  <CircleArrowRight02Icon
                    width={17}
                    height={17}
                    className="text-accent"
                  />
                </span>
              </SiteLink>
            ))}
          </div>
        </section>

        {/* All other roles */}
        {otherPersonas.length > 0 && (
          <section>
            <p className="mb-4 text-[15px] font-medium text-ink-muted">
              {t("all_roles")}
            </p>
            <div className="grid gap-3 sm:grid-cols-2 md:grid-cols-3">
              {otherPersonas.map((persona) => (
                <SiteLink
                  key={persona.slug}
                  href={`/for/${persona.slug}`}
                  className={surfaceVariants({
                    size: "lg",
                    className:
                      "rounded-[2rem] group flex flex-col gap-2 transition-colors hover:bg-card-hover",
                  })}
                >
                  <h2 className="text-base font-semibold text-ink-strong transition-colors group-hover:text-accent">
                    {persona.role}
                  </h2>
                  <p className="flex-1 text-sm leading-relaxed text-ink-muted">
                    {persona.metaDescription}
                  </p>
                  <span className="mt-1 flex items-center gap-1 text-xs text-ink-faint transition-colors group-hover:text-ink-body">
                    {t("read_more")}
                    <CircleArrowRight02Icon width={14} height={14} />
                  </span>
                </SiteLink>
              ))}
            </div>
          </section>
        )}
      </div>
      <FinalSection />
    </>
  );
}

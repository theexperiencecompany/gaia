import { surfaceVariants } from "@shared/cards/surface";
import { HubSectionHeader } from "@/components/seo/HubSectionHeader";
import { buttonVariants } from "@/components/shared/buttonVariants";
import { PageGaia } from "@/components/shared/PageGaia";
import "../../../styles/content.css";
import type { Metadata } from "next";
import type { ImageProps } from "next/image";
import { getTranslations, setRequestLocale } from "next-intl/server";
import { BrandIcon } from "@/components/seo/BrandIcon";
import JsonLd from "@/components/seo/JsonLd";
import { SiteLink } from "@/components/seo/SiteLink";
import type { AlternativeData } from "@/features/alternatives/data/alternativesData";
import { getTranslatedAlternatives } from "@/features/alternatives/data/getTranslatedAlternative";
import FinalSection from "@/features/landing/components/sections/FinalSection";
import { generateLocalizedPageMetadata } from "@/i18n/getAlternates";
import { hubCardLoading } from "@/lib/hubPagination";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

interface PageProps {
  readonly params: Promise<{ readonly locale: string }>;
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: "alternatives" });
  return generateLocalizedPageMetadata({
    title: t("hub_meta_title"),
    description: t("hub_meta_description"),
    path: "/alternative-to",
    card: { title: t("hub_title"), pose: "door" },
    markdown: true,
    keywords: [
      "notion alternative",
      "chatgpt alternative",
      "todoist alternative",
      "zapier alternative",
      "superhuman alternative",
      "obsidian alternative",
      "ai productivity assistant",
      `best productivity tools ${new Date().getFullYear()}`,
    ],
    locale,
  });
}

/** The alternatives message naming each category's section heading. */
const CATEGORY_LABEL_KEYS = {
  "productivity-suite": "category_productivity_suite",
  "ai-assistant": "category_ai_assistant",
  calendar: "category_calendar",
  email: "category_email",
  "task-manager": "category_task_manager",
  automation: "category_automation",
  notes: "category_notes",
} as const satisfies Record<AlternativeData["category"], string>;

const CATEGORY_ORDER: AlternativeData["category"][] = [
  "ai-assistant",
  "productivity-suite",
  "task-manager",
  "email",
  "calendar",
  "automation",
  "notes",
];

function AlternativeCard({
  alt,
  fitLabel,
  loading,
}: {
  readonly alt: AlternativeData;
  readonly fitLabel: string;
  readonly loading: ImageProps["loading"];
}) {
  return (
    <SiteLink
      href={`/alternative-to/${alt.slug}`}
      className={surfaceVariants({
        size: "lg",
        className:
          "rounded-[2rem] group flex flex-col gap-3 transition-colors hover:bg-card-hover",
      })}
    >
      <BrandIcon
        size={48}
        decorative
        name={alt.name}
        slug={alt.slug}
        loading={loading}
      />
      <h3 className="text-lg font-medium text-ink-strong transition-colors group-hover:text-accent">
        {alt.name}
      </h3>
      <p className="text-sm text-ink-faint">{alt.tagline}</p>
      <div
        className="mt-auto flex items-center gap-1.5 pt-2"
        role="img"
        aria-label={`${fitLabel}: ${alt.gaiaFitScore}/5`}
      >
        {[0, 1, 2, 3, 4].map((i) => (
          <span
            key={`pip-${i}`}
            className={`inline-block h-2 w-2 rounded-full ${i < alt.gaiaFitScore ? "bg-success" : "bg-control"}`}
          />
        ))}
        <span className="ml-1 text-xs text-ink-faint">
          {alt.gaiaFitScore}/5
        </span>
      </div>
    </SiteLink>
  );
}

export default async function AlternativesHubPage({ params }: PageProps) {
  const { locale } = await params;
  setRequestLocale(locale);
  const [t, tCommon, allAlternatives] = await Promise.all([
    getTranslations({ locale, namespace: "alternatives" }),
    getTranslations({ locale, namespace: "common" }),
    getTranslatedAlternatives(locale),
  ]);
  // Pre-group by category since getAlternativesByCategory is now async — avoids
  // awaiting inside JSX render.
  const byCategory = new Map<string, typeof allAlternatives>();
  for (const alt of allAlternatives) {
    const list = byCategory.get(alt.category) ?? [];
    list.push(alt);
    byCategory.set(alt.category, list);
  }
  const pageCategories = CATEGORY_ORDER.flatMap((category) => {
    const items = byCategory.get(category) ?? [];
    return items.length > 0 ? [[category, items] as const] : [];
  });

  const webPageSchema = generateWebPageSchema(
    t("hub_meta_title"),
    t("hub_meta_description"),
    `${siteConfig.url}/alternative-to`,
    [
      { name: "Home", url: siteConfig.url },
      { name: t("breadcrumb"), url: `${siteConfig.url}/alternative-to` },
    ],
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: t("breadcrumb"), url: `${siteConfig.url}/alternative-to` },
  ]);

  const itemListSchema = generateItemListSchema(
    allAlternatives.map((a) => ({
      name: t("best_name_alternative", { name: a.name }),
      url: `${siteConfig.url}/alternative-to/${a.slug}`,
    })),
  );

  return (
    <>
      <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />

      <div className="mx-auto max-w-6xl px-6 pt-36 pb-24">
        <header className="mb-16 text-center">
          <PageGaia pose="door" />
          <h1 className="title-page mb-4">{t("hub_title")}</h1>
          <p className="mx-auto max-w-2xl text-xl text-ink-muted">
            {t("hub_subtitle")}
          </p>
        </header>

        <div className="space-y-20">
          {pageCategories.map(([category, items], sectionIndex) => (
            <section key={category}>
              <HubSectionHeader title={t(CATEGORY_LABEL_KEYS[category])} />
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                {items.map((alt, index) => (
                  <AlternativeCard
                    key={alt.slug}
                    alt={alt}
                    fitLabel={t("fit_score")}
                    loading={hubCardLoading(sectionIndex, index)}
                  />
                ))}
              </div>
            </section>
          ))}
        </div>

        <section
          className={surfaceVariants({
            size: "lg",
            className: "rounded-[2rem] mt-20 text-center",
          })}
        >
          <h2 className="title-part mb-3">{t("dont_see_your_tool")}</h2>
          <p className="mx-auto mb-6 max-w-lg text-ink-muted">
            {t("dont_see_your_tool_desc")}
          </p>
          <SiteLink
            href="/compare"
            className={buttonVariants({ variant: "primary" })}
          >
            {tCommon("view_comparisons")}
          </SiteLink>
        </section>
      </div>

      <FinalSection />
    </>
  );
}

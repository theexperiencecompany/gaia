import type {
  HomeIcon,
  HomeProps,
  HomeUseCase,
} from "@heygaia/effect-ui/pages/marketing/HomePage";
import type { Metadata } from "next";
import { getImageProps } from "next/image";
import LandingPageClient from "@/app/[locale]/(landing)/client";
import { EffectMarketingHomeBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { iconPaths } from "@/config/iconPaths.generated";
import { getIconPath, getToolIconConfig } from "@/config/toolIconConfig";
import { getLatestRelease } from "@/features/landing/utils/getLatestRelease";
import { ADVERTISED_PRO_MONTHLY } from "@/features/pricing/advertisedPrice";
import { getPlansServer } from "@/features/pricing/lib/serverPricingApi";
import {
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_MAP,
} from "@/features/workflows/constants/workflowIconCatalog";
import { serverApi } from "@/lib/api/server";
import { homepageFAQs } from "@/lib/faq";
import {
  generateBreadcrumbSchema,
  generateFAQSchema,
  generatePageMetadata,
  generateProductSchema,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

// ISR: gives the homepage a stable incremental-cache entry so OpenNext's
// cache interception serves it without a full Next server cold-start, and
// refreshes the time-of-day seed hourly instead of freezing it at build time.
export const revalidate = 3600;

export const metadata: Metadata = generatePageMetadata({
  title: siteConfig.name,
  description:
    "GAIA is the proactive personal AI assistant that triages your email, plans your calendar, and runs your workflows, right inside WhatsApp and Telegram.",
  path: "/",
  keywords: [
    "personal AI assistant",
    "productivity tool",
    "task automation",
    "email management",
    "meeting scheduler",
    "AI productivity",
    "workflow automation",
    "smart assistant",
    "digital assistant",
    "AI task manager",
  ],
});

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

const EXPLORE_TIMEOUT_MS = 10_000;
const GITHUB_TIMEOUT_MS = 8_000;
const GITHUB_CONTRIBUTORS =
  "https://api.github.com/repos/theexperiencecompany/gaia/contributors";

/** One glyph as the Effect page draws it: paths on the 24x24 grid. */
const glyphIcon = (
  name: string,
  color: string,
  background: string,
): HomeIcon | null => {
  const glyph = iconPaths[name];
  if (!glyph) return null;
  return {
    src: null,
    paths: glyph.paths.map((d) => ({ d })),
    color,
    background,
  };
};

/**
 * `getToolCategoryIcon`'s resting tile for one step category, resolved to the
 * image URL or path data the Effect page renders. The config is the same
 * shared registry the React card reads, so both branches pick one icon.
 */
const categoryIcon = (category: string): HomeIcon | null => {
  const config = getToolIconConfig(category);
  if (!config) return null;

  if (config.isImage) {
    const src = getIconPath(category);
    return src === null
      ? null
      : {
          src,
          paths: [],
          color: config.iconColorRaw,
          background: config.bgColorRaw,
        };
  }

  return glyphIcon(config.icon, config.iconColorRaw, config.bgColorRaw);
};

const accentIcon = (
  icon: string | null | undefined,
  color: string | null | undefined,
): HomeIcon | null => {
  if (icon === null || icon === undefined) return null;
  if (!WORKFLOW_ICON_MAP.has(icon)) return null;
  const resolved = color ?? "#e4e4e7";
  return glyphIcon(icon, resolved, `${resolved}${WORKFLOW_ICON_BG_ALPHA}`);
};

/** The explore catalogue the home grid renders, with icons already resolved. */
const buildUseCases = async (): Promise<readonly HomeUseCase[]> => {
  const client = serverApi();
  if (client === null) return [];

  try {
    const { data, error } = await client.GET("/api/v1/workflows/explore", {
      params: { query: { limit: 50, offset: 0 } },
      signal: AbortSignal.timeout(EXPLORE_TIMEOUT_MS),
    });
    if (error !== undefined || data === undefined) return [];

    return data.workflows.map((workflow) => {
      const stepCategories = Array.from(
        new Set(workflow.steps.map((step) => step.category)),
      );
      const icons = stepCategories
        .map(categoryIcon)
        .filter((icon): icon is HomeIcon => icon !== null);

      return {
        id: workflow.id,
        title: workflow.title,
        description: workflow.description,
        href: workflow.slug ? `/use-cases/${workflow.slug}` : null,
        categories:
          workflow.categories && workflow.categories.length > 0
            ? workflow.categories
            : ["featured"],
        accent: accentIcon(workflow.icon, workflow.icon_color),
        stepIcons: icons.slice(0, 3),
        overflow: Math.max(0, stepCategories.length - 3),
        executions: workflow.total_executions ?? 0,
      };
    });
  } catch {
    return [];
  }
};

/** The strip the React section draws after its GitHub query resolves. */
const buildContributors = async (): Promise<HomeProps["contributors"]> => {
  const isBot = (login: string): boolean => {
    const name = login.toLowerCase();
    return (
      name.includes("bot") ||
      name.includes("dependabot") ||
      name.includes("actions-user") ||
      name.includes("github-actions")
    );
  };

  try {
    const [topResponse, countResponse] = await Promise.all([
      fetch(`${GITHUB_CONTRIBUTORS}?per_page=30&page=1`, {
        headers: { Accept: "application/vnd.github+json" },
        signal: AbortSignal.timeout(GITHUB_TIMEOUT_MS),
        next: { revalidate: 3600 },
      }),
      fetch(`${GITHUB_CONTRIBUTORS}?per_page=1&anon=true`, {
        headers: { Accept: "application/vnd.github+json" },
        signal: AbortSignal.timeout(GITHUB_TIMEOUT_MS),
        next: { revalidate: 3600 },
      }),
    ]);
    if (!topResponse.ok || !countResponse.ok) return null;

    const top = (await topResponse.json()) as {
      login: string;
      avatar_url: string;
      html_url: string;
      type?: string;
    }[];

    const link = countResponse.headers.get("link");
    const lastPage = link?.includes('rel="last"')
      ? Number(/&page=(\d+)>; rel="last"/.exec(link)?.[1] ?? 1)
      : ((await countResponse.json()) as unknown[]).length;

    return {
      avatars: top
        .filter(
          (contributor) =>
            !isBot(contributor.login) && contributor.type !== "Bot",
        )
        .slice(0, 8)
        .map((contributor) => ({
          login: contributor.login,
          avatarUrl: contributor.avatar_url,
          href: contributor.html_url,
        })),
      total: lastPage,
    };
  } catch {
    return null;
  }
};

/**
 * The Effect branch's snapshot. The plans and the explore catalogue are the
 * same reads the React page makes from the browser; resolving them here gives
 * both branches one response to paint.
 */
const buildHomeContent = async (
  latestRelease: ReturnType<typeof getLatestRelease>,
): Promise<HomeProps> => {
  const plans = await getPlansServer().catch(() => []);
  const useCases = await buildUseCases();
  const contributors = await buildContributors();
  // The React hero paints `next/image`'s optimized wallpaper, so the Effect
  // hero takes the same loader output instead of the raw asset and its
  // different resampling.
  const { props: wallpaper } = getImageProps({
    src: "/images/wallpapers/ethereal_alpine_valley.webp",
    width: 1920,
    height: 1080,
    alt: "Hero wallpaper",
    sizes: "100vw",
    priority: true,
  });
  const heroBotIcons = [
    "/images/icons/macos/whatsapp.webp",
    "/images/icons/macos/slack.webp",
    "/images/icons/macos/discord.webp",
    "/images/icons/macos/telegram.webp",
  ].map((src) => {
    const { props: icon } = getImageProps({
      src,
      width: 28,
      height: 28,
      alt: "",
    });
    return {
      src: icon.src,
      srcSet: icon.srcSet ?? null,
      sizes: icon.sizes ?? null,
    };
  });

  return {
    latestRelease,
    heroWallpaper: {
      src: wallpaper.src,
      srcSet: wallpaper.srcSet ?? null,
      sizes: wallpaper.sizes ?? null,
    },
    heroBotIcons,
    plans,
    faqs: homepageFAQs,
    useCases,
    contributors,
    advertisedMonthly: {
      amount: ADVERTISED_PRO_MONTHLY.amount,
      currency: ADVERTISED_PRO_MONTHLY.currency,
    },
  };
};

interface LandingPageProps {
  searchParams: Promise<{ effect?: string }>;
}

export default async function LandingPage({
  searchParams,
}: Readonly<LandingPageProps>) {
  const { effect } = await searchParams;
  const latestRelease = getLatestRelease();
  const webPageSchema = generateWebPageSchema(
    siteConfig.name,
    siteConfig.description,
    siteConfig.url,
  );

  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
  ]);
  const faqSchema = generateFAQSchema(homepageFAQs);

  return (
    <>
      {/* The hero wallpaper preload is emitted automatically by next/image's
          `priority` prop (verified in the rendered HTML), so no manual <link
          rel="preload"> is needed — a manual one points at the raw asset URL,
          not the optimized /_next/image URL the component actually fetches, so
          it just wastes bandwidth on the LCP path. */}
      <JsonLd
        data={[
          webPageSchema,
          breadcrumbSchema,
          faqSchema,
          generateProductSchema(),
        ]}
      />
      {effect === "1" && EFFECT_UI_ENABLED ? (
        <EffectMarketingHomeBranch
          apiBaseUrl={API_BASE_URL}
          content={await buildHomeContent(latestRelease)}
        />
      ) : (
        <LandingPageClient latestRelease={latestRelease} />
      )}
    </>
  );
}

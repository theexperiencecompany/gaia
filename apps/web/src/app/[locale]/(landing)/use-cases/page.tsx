import type { Metadata } from "next";
import UseCasesPageClient from "@/app/[locale]/(landing)/use-cases/client";
import { EffectMarketingUseCasesBranch } from "@/components/effect/EffectMarketingBranch";
import JsonLd from "@/components/seo/JsonLd";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  getCommunityWorkflowsServer,
  getExploreWorkflowsServer,
} from "@/features/workflows/lib/serverWorkflowsApi";
import { getImageDimensions } from "@/lib/imageDimensions";
import {
  generateBreadcrumbSchema,
  generateItemListSchema,
  generatePageMetadata,
  generateWebPageSchema,
  siteConfig,
} from "@/lib/seo";

export const metadata: Metadata = generatePageMetadata({
  title: "AI Workflow Use Cases: Automate Email and Meetings",
  description:
    "Browse workflows that automate email, meetings, and scheduling with GAIA, including ones built by the community that you can run in your own account.",
  path: "/use-cases",
  image: "/api/og/use-cases",
  keywords: [
    "GAIA workflows",
    "AI automation workflows",
    "productivity workflows",
    "use cases",
    "automation examples",
    "community workflows",
    "AI task automation",
  ],
});

export const revalidate = 3600; // Revalidate every hour

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";
const EXPLORE_LIMIT = 50;
const BLUEPRINT = getImageDimensions("/images/wallpapers/blueprint.webp");

interface UseCasesPageProps {
  readonly searchParams: Promise<{ effect?: string }>;
}

export default async function UseCasesPage({
  searchParams,
}: UseCasesPageProps) {
  const { effect } = await searchParams;
  const { workflows: communityWorkflows } =
    await getCommunityWorkflowsServer(8);

  const webPageSchema = generateWebPageSchema(
    "Use Cases & Workflows",
    "Explore powerful workflows and use cases for GAIA. Discover how others are using AI to automate tasks.",
    `${siteConfig.url}/use-cases`,
    [
      { name: "Home", url: siteConfig.url },
      { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
    ],
  );
  const breadcrumbSchema = generateBreadcrumbSchema([
    { name: "Home", url: siteConfig.url },
    { name: "Use Cases", url: `${siteConfig.url}/use-cases` },
  ]);
  const itemListInput: Array<{ name: string; url: string }> = [];
  for (const workflow of communityWorkflows) {
    if (!workflow.slug) continue;
    itemListInput.push({
      name: workflow.title,
      url: `${siteConfig.url}/use-cases/${workflow.slug}`,
    });
  }
  const itemListSchema = generateItemListSchema(itemListInput);

  if (effect === "1" && EFFECT_UI_ENABLED) {
    // The React section reads explore workflows through a client query; the
    // preview asks the same endpoint server-side so both branches settle on
    // the same snapshot.
    let exploreWorkflows: Awaited<
      ReturnType<typeof getExploreWorkflowsServer>
    > = [];
    try {
      exploreWorkflows = await getExploreWorkflowsServer(EXPLORE_LIMIT);
    } catch (error) {
      console.error("Failed to fetch explore workflows:", error);
    }

    const toCard = (workflow: (typeof exploreWorkflows)[number]) => ({
      id: workflow.id,
      title: workflow.title,
      description: workflow.description,
      actionType: "workflow",
      icon: workflow.icon,
      iconColor: workflow.icon_color,
      slug: workflow.slug,
      steps: workflow.steps.map((step) => ({ category: step.category })),
      categories: workflow.categories ?? ["featured"],
      totalExecutions: workflow.total_executions ?? 0,
      creator: workflow.creator,
    });

    const dynamicCategories = Array.from(
      new Set(
        exploreWorkflows.flatMap((workflow) => workflow.categories ?? []),
      ),
    )
      .filter((category) => category !== "featured")
      .toSorted((a, b) => a.localeCompare(b));
    const categories = ["all", "featured", "workflows", ...dynamicCategories];

    return (
      <>
        <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />
        <div className="relative h-fit min-h-screen pt-16 sm:pt-24">
          <EffectMarketingUseCasesBranch
            apiBaseUrl={API_BASE_URL}
            content={{
              heading: "See what's Possible",
              paragraph:
                "These are the workflows GAIA runs for people every day: triaging email, preparing for meetings, protecting focus time, turning conversations into tasks, and keeping the tools a project depends on in sync. Filter by category to find a pattern close to your own work, then open a use case to see the trigger, the steps involved, and the tools it uses. You can run a workflow as shown, adapt it to your accounts, or describe the outcome you want in plain English and let GAIA assemble the equivalent. The community section below collects workflows published by other users; open one to see how it is built, then run it yourself. New examples appear as the product and the community grow.",
              categories,
              cards: exploreWorkflows.map(toCard),
              community: {
                heading: "Published by The Community",
                subtitle: "Discover what others are building with GAIA",
                empty: "No community workflows available yet",
                cards: communityWorkflows.map((workflow) => ({
                  id: workflow.id,
                  title: workflow.title,
                  description: workflow.description,
                  actionType: "workflow",
                  icon: workflow.icon,
                  iconColor: workflow.icon_color,
                  slug: workflow.slug,
                  steps: workflow.steps.map((step) => ({
                    category: step.category,
                  })),
                  categories: workflow.categories ?? [],
                  totalExecutions: workflow.total_executions ?? 0,
                  creator: workflow.creator,
                })),
              },
              cta: {
                title: "Publish Your Own Workflow",
                description:
                  "Build and share your automation ideas with the GAIA community",
                linkLabel: "Learn How",
                href: `${
                  process.env.NODE_ENV === "development"
                    ? "http://localhost:3001"
                    : "https://docs.heygaia.io"
                }/guides/marketplace`,
                imageSrc: "/images/wallpapers/blueprint.webp",
                imageWidth: BLUEPRINT.width,
                imageHeight: BLUEPRINT.height,
              },
            }}
          />
        </div>
      </>
    );
  }

  return (
    <div className="relative h-fit min-h-screen pt-16 sm:pt-24">
      {/* No FAQPage schema here: this list page renders no visible FAQs,
          and FAQ rich results require the questions to be on the page. */}
      <JsonLd data={[webPageSchema, breadcrumbSchema, itemListSchema]} />

      <UseCasesPageClient communityWorkflows={communityWorkflows} />
    </div>
  );
}
